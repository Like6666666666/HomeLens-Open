package com.homelens.app;

import android.annotation.SuppressLint;
import android.app.Activity;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.os.BatteryManager;
import android.os.Handler;
import android.os.Looper;
import android.os.PowerManager;
import android.graphics.Color;
import android.net.Uri;
import android.net.wifi.WifiManager;
import android.os.Bundle;
import android.text.TextUtils;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.view.Window;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.FrameLayout;
import android.widget.ProgressBar;
import android.widget.TextView;

import com.chaquo.python.PyObject;
import com.chaquo.python.Python;
import com.chaquo.python.android.AndroidPlatform;

import java.io.File;
import java.io.FileOutputStream;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;

/**
 * HomeLens 全屋镜 Android 壳：
 * 在进程内用 Chaquopy 启动 HomeLens Python 服务（含内嵌 PowerLens 采集 + 局域网聚合），
 * 然后由全屏 WebView 加载 http://127.0.0.1:<port>/ 呈现完整应用。
 */
public class MainActivity extends Activity {
    private static final int FILE_CHOOSER_REQUEST = 1001;
    private static final int BG = Color.parseColor("#0A1422");
    private static final int TEXT = Color.parseColor("#E9F3FF");
    private static final int MUTED = Color.parseColor("#8FA8C7");

    private WebView webView;
    private TextView statusView;
    private ProgressBar progressBar;
    private FrameLayout root;
    private ValueCallback<Uri[]> filePathCallback;
    private WifiManager.MulticastLock multicastLock;
    private volatile int serverPort = 0;
    private volatile boolean bootFailed = false;
    private Handler envHandler;
    private Runnable envTicker;
    private Handler bootHandler;
    private Runnable bootTicker;
    private String appVersion = "";
    private File bootStageFile;

    @SuppressLint("SetJavaScriptEnabled")
    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        Window window = getWindow();
        window.setStatusBarColor(BG);
        window.setNavigationBarColor(BG);

        root = new FrameLayout(this);
        root.setBackgroundColor(BG);
        setContentView(root);

        // 全屏 WebView（先隐藏，服务就绪并加载页面后显示，避免白屏闪烁）
        webView = new WebView(this);
        webView.setBackgroundColor(BG);
        webView.setVisibility(View.INVISIBLE);
        WebSettings ws = webView.getSettings();
        ws.setJavaScriptEnabled(true);
        ws.setDomStorageEnabled(true);
        ws.setDatabaseEnabled(true);
        ws.setAllowFileAccess(false);
        ws.setAllowContentAccess(true);
        ws.setLoadsImagesAutomatically(true);
        ws.setMediaPlaybackRequiresUserGesture(false);
        ws.setMixedContentMode(WebSettings.MIXED_CONTENT_ALWAYS_ALLOW);
        ws.setCacheMode(WebSettings.LOAD_DEFAULT);
        ws.setUserAgentString(ws.getUserAgentString() + " HomeLensAndroid/0.5.6");
        try {
            appVersion = getPackageManager().getPackageInfo(getPackageName(), 0).versionName;
        } catch (Exception ignored) {
            appVersion = "";
        }
        bootStageFile = new File(new File(getFilesDir(), "data"), "boot_stage.txt");

        webView.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                Uri uri = request.getUrl();
                String host = uri.getHost();
                if ("127.0.0.1".equals(host) || "localhost".equals(host)) return false;
                // 外链用系统浏览器打开，避免把应用 WebView 导航走
                try {
                    startActivity(new Intent(Intent.ACTION_VIEW, uri));
                } catch (Exception ignored) {
                }
                return true;
            }

            @Override
            public void onPageFinished(WebView view, String url) {
                if (!bootFailed && serverPort > 0 && url != null && url.startsWith("http://127.0.0.1:" + serverPort)) {
                    // 必须隐藏整个 splash 容器（含背景与 ProgressBar），只隐藏 statusView 会让转圈一直盖在网页上
                    Object splashTag = statusView.getTag();
                    if (splashTag instanceof View) ((View) splashTag).setVisibility(View.GONE);
                    statusView.setVisibility(View.GONE);
                    if (progressBar != null) progressBar.setVisibility(View.GONE);
                    webView.setVisibility(View.VISIBLE);
                }
            }

            @Override
            public void onReceivedError(WebView view, WebResourceRequest request, android.webkit.WebResourceError error) {
                if (request != null && request.isForMainFrame()) {
                    showStatus("页面加载失败：" + error.getDescription() + "\n可尝试返回后重试，或重启应用。", true);
                }
            }
        });

        webView.setWebChromeClient(new WebChromeClient() {
            @Override
            public boolean onShowFileChooser(WebView view, ValueCallback<Uri[]> callback, FileChooserParams params) {
                if (filePathCallback != null) filePathCallback.onReceiveValue(null);
                filePathCallback = callback;
                Intent intent = new Intent(Intent.ACTION_GET_CONTENT);
                intent.addCategory(Intent.CATEGORY_OPENABLE);
                // 走位视频 / 扫描 JSON / house_v1.zip 的 MIME 标记不统一，统一用 */* 让用户自选文件
                intent.setType("*/*");
                if (params != null && params.getMode() == FileChooserParams.MODE_OPEN_MULTIPLE) {
                    intent.putExtra(Intent.EXTRA_ALLOW_MULTIPLE, true);
                }
                try {
                    startActivityForResult(Intent.createChooser(intent, "选择文件"), FILE_CHOOSER_REQUEST);
                } catch (Exception e) {
                    filePathCallback = null;
                    return false;
                }
                return true;
            }
        });

        root.addView(webView, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));

        // 启动等待界面
        FrameLayout splash = new FrameLayout(this);
        splash.setBackgroundColor(BG);
        statusView = new TextView(this);
        statusView.setTextColor(TEXT);
        statusView.setTextSize(15f);
        statusView.setGravity(Gravity.CENTER);
        statusView.setLineSpacing(0f, 1.35f);
        statusView.setText("HomeLens v" + appVersion + "\n\n正在启动本地服务…\n首次启动会初始化 Python 运行时（约 5–20 秒）");
        splash.addView(statusView, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT, Gravity.CENTER));
        progressBar = new ProgressBar(this);
        FrameLayout.LayoutParams plp = new FrameLayout.LayoutParams(dp(36), dp(36), Gravity.CENTER_HORIZONTAL | Gravity.BOTTOM);
        plp.bottomMargin = dp(92);
        splash.addView(progressBar, plp);
        root.addView(splash, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        statusView.setTag(splash);

        acquireMulticastLock();
        writeAndroidEnv();
        startAndroidEnvTicker();
        startBootStageTicker();
        bootPython();
    }

    /**
     * 把 Android 电池 / 充电 / 亮屏状态写到 filesDir/data/android_env.json。
     * 内嵌 PowerLens 通过 HOMELENS_ANDROID_ENV 读取，用于“手机功耗总耗电”和“大肥鱼玩手机”状态判断。
     * 不申请任何额外权限：ACTION_BATTERY_CHANGED 为系统粘性广播，isInteractive 为公开 API。
     */
    private void writeAndroidEnv() {
        try {
            Intent battery = registerReceiver(null, new IntentFilter(Intent.ACTION_BATTERY_CHANGED));
            int level = -1, scale = 100, status = -1, tempTenths = 0;
            if (battery != null) {
                level = battery.getIntExtra(BatteryManager.EXTRA_LEVEL, -1);
                scale = battery.getIntExtra(BatteryManager.EXTRA_SCALE, 100);
                status = battery.getIntExtra(BatteryManager.EXTRA_STATUS, -1);
                tempTenths = battery.getIntExtra(BatteryManager.EXTRA_TEMPERATURE, 0);
            }
            double percent = (level >= 0 && scale > 0) ? Math.min(100.0, Math.max(0.0, level * 100.0 / scale)) : -1.0;
            boolean charging = status == BatteryManager.BATTERY_STATUS_CHARGING
                    || status == BatteryManager.BATTERY_STATUS_FULL;
            double tempC = tempTenths / 10.0;
            boolean screenOn = false;
            PowerManager pm = (PowerManager) getSystemService(Context.POWER_SERVICE);
            if (pm != null) screenOn = pm.isInteractive();
            File dir = new File(getFilesDir(), "data");
            if (!dir.exists()) dir.mkdirs();
            File dst = new File(dir, "android_env.json");
            File tmp = new File(dir, "android_env.json.tmp");
            String json = String.format(Locale.US,
                    "{\"updated_at\":%.0f,\"battery_percent\":%.1f,\"charging\":%s,"
                            + "\"screen_on\":%s,\"temp_c\":%.1f,\"status\":%d}",
                    System.currentTimeMillis() / 1000.0, percent, charging, screenOn, tempC, status);
            try (FileOutputStream fos = new FileOutputStream(tmp)) {
                fos.write(json.getBytes(StandardCharsets.UTF_8));
                fos.flush();
                fos.getFD().sync();
            }
            if (dst.exists()) dst.delete();
            if (!tmp.renameTo(dst)) {
                try (FileOutputStream fos = new FileOutputStream(dst)) {
                    fos.write(json.getBytes(StandardCharsets.UTF_8));
                }
            }
        } catch (Exception ignored) {
            // 状态文件写入失败不影响 App 启动；PowerLens 会退回模型估算
        }
    }

    private void startAndroidEnvTicker() {
        if (envHandler == null) envHandler = new Handler(Looper.getMainLooper());
        envTicker = new Runnable() {
            @Override
            public void run() {
                writeAndroidEnv();
                if (envHandler != null && envTicker == this) envHandler.postDelayed(this, 3000);
            }
        };
        envHandler.postDelayed(envTicker, 3000);
    }

    private static void writeBootStage(File file, String text) {
        if (file == null) return;
        try {
            File dir = file.getParentFile();
            if (dir != null && !dir.exists()) dir.mkdirs();
            try (FileOutputStream fos = new FileOutputStream(file)) {
                fos.write(text.getBytes(StandardCharsets.UTF_8));
            }
        } catch (Exception ignored) {
        }
    }

    private static String readBootStage(File file) {
        if (file == null || !file.exists()) return null;
        try {
            byte[] buf = new byte[(int) Math.min(file.length(), 4096)];
            try (java.io.FileInputStream fis = new java.io.FileInputStream(file)) {
                int n = fis.read(buf);
                if (n <= 0) return null;
                return new String(buf, 0, n, StandardCharsets.UTF_8).trim();
            }
        } catch (Exception ignored) {
            return null;
        }
    }

    /** 每 400ms 读取 Python 启动桥写入的 boot_stage.txt，把当前启动阶段显示在启动页上，便于真机定位卡点。 */
    private void startBootStageTicker() {
        if (bootHandler == null) bootHandler = new Handler(Looper.getMainLooper());
        bootTicker = new Runnable() {
            @Override
            public void run() {
                if (!bootFailed && statusView != null) {
                    Object tag = statusView.getTag();
                    boolean splashVisible = tag instanceof View && ((View) tag).getVisibility() == View.VISIBLE;
                    if (splashVisible) {
                        String stage = readBootStage(bootStageFile);
                        if (stage != null && !stage.isEmpty()) {
                            String ver = appVersion.isEmpty() ? "" : " v" + appVersion;
                            statusView.setText("HomeLens" + ver + "\n\n正在启动本地服务…\n" + stage
                                    + "\n\n首次启动会初始化 Python 运行时（约 5–20 秒）");
                        }
                    }
                }
                if (bootHandler != null && bootTicker == this) bootHandler.postDelayed(this, 400);
            }
        };
        bootHandler.postDelayed(bootTicker, 400);
    }

    @Override
    protected void onResume() {
        super.onResume();
        writeAndroidEnv();
    }

    @Override
    protected void onPause() {
        writeAndroidEnv();
        super.onPause();
    }

    private int dp(int v) {
        return Math.round(getResources().getDisplayMetrics().density * v);
    }

    private void showStatus(String text, boolean failed) {
        runOnUiThread(() -> {
            bootFailed = failed;
            statusView.setText(text);
            if (progressBar != null) progressBar.setVisibility(failed ? View.GONE : View.VISIBLE);
            Object tag = statusView.getTag();
            if (tag instanceof View) ((View) tag).setVisibility(View.VISIBLE);
            if (failed) {
                webView.setVisibility(View.INVISIBLE);
            }
        });
    }

    private void acquireMulticastLock() {
        try {
            WifiManager wm = (WifiManager) getApplicationContext().getSystemService(Context.WIFI_SERVICE);
            if (wm != null) {
                multicastLock = wm.createMulticastLock("homelens-lan");
                multicastLock.setReferenceCounted(false);
                multicastLock.acquire();
            }
        } catch (Exception ignored) {
            // 没有 Wi-Fi 或无权限时不影响局域网广播的发送/监听
        }
    }

    private void bootPython() {
        final Context appContext = getApplicationContext();
        new Thread(() -> {
            try {
                writeBootStage(bootStageFile, "初始化 Python 运行时…");
                if (!Python.isStarted()) Python.start(new AndroidPlatform(appContext));
                writeBootStage(bootStageFile, "加载 HomeLens 启动桥…");
                PyObject bridge = Python.getInstance().getModule("homelens.android_bridge");
                File dataDir = new File(getFilesDir(), "data");
                // 启动 HomeLens HTTP 服务（Chaquopy 进程内，仅监听 127.0.0.1 随机端口）
                writeBootStage(bootStageFile, "启动 HomeLens 本地服务…");
                // 显式 defer_powerlens=true：先返回端口加载首屏，PowerLens 在后台线程启用
                PyObject portObj = bridge.callAttr("start", dataDir.getAbsolutePath(), "127.0.0.1", 0, true);
                int port = portObj.toInt();
                serverPort = port;
                runOnUiThread(() -> webView.loadUrl("http://127.0.0.1:" + port + "/"));
            } catch (Throwable t) {
                StringBuilder sb = new StringBuilder();
                Throwable cur = t;
                int depth = 0;
                while (cur != null && depth < 4) {
                    sb.append(depth == 0 ? "" : "\n由：").append(cur.getClass().getSimpleName()).append(": ").append(cur.getMessage());
                    cur = cur.getCause();
                    depth++;
                }
                showStatus("HomeLens 启动失败\n\n" + sb + "\n\n可能是 APK 缺少 Python 依赖（如 Pillow / psutil）。请安装最新版 APK；若仍失败，请截图此页反馈给开发者。", true);
            }
        }, "homelens-boot").start();
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        if (requestCode == FILE_CHOOSER_REQUEST) {
            Uri[] results = null;
            if (resultCode == RESULT_OK && data != null) {
                if (data.getClipData() != null) {
                    List<Uri> uris = new ArrayList<>();
                    int count = data.getClipData().getItemCount();
                    for (int i = 0; i < count; i++) {
                        Uri u = data.getClipData().getItemAt(i).getUri();
                        if (u != null) uris.add(u);
                    }
                    if (!uris.isEmpty()) results = uris.toArray(new Uri[0]);
                } else if (data.getData() != null) {
                    results = new Uri[]{data.getData()};
                }
            }
            if (filePathCallback != null) {
                filePathCallback.onReceiveValue(results);
                filePathCallback = null;
            }
            return;
        }
        super.onActivityResult(requestCode, resultCode, data);
    }

    @Override
    public void onBackPressed() {
        if (webView != null && webView.getVisibility() == View.VISIBLE && webView.canGoBack()) {
            webView.goBack();
            return;
        }
        super.onBackPressed();
    }

    @Override
    protected void onDestroy() {
        try {
            if (bootHandler != null && bootTicker != null) bootHandler.removeCallbacks(bootTicker);
            bootHandler = null;
            bootTicker = null;
        } catch (Exception ignored) {
        }
        try {
            if (envHandler != null && envTicker != null) envHandler.removeCallbacks(envTicker);
            envHandler = null;
            envTicker = null;
        } catch (Exception ignored) {
        }
        try {
            if (multicastLock != null && multicastLock.isHeld()) multicastLock.release();
        } catch (Exception ignored) {
        }
        try {
            if (webView != null) {
                webView.stopLoading();
                webView.destroy();
            }
        } catch (Exception ignored) {
        }
        super.onDestroy();
    }
}
