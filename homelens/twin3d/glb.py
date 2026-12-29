"""极简 GLB（glTF 2.0 二进制）写入器 / 校验器，仅依赖标准库。

用于把户型壳体（墙 / 地板 / 门窗）和程序化家具生成真实可被 Three.js GLTFLoader
加载的 .glb 文件，单位米、Y 轴向上、右手坐标系。
"""
from __future__ import annotations

import json
import math
import struct
from dataclasses import dataclass, field
from typing import Any, Iterable

Color = tuple[float, float, float]


def hex_color(value: str | Color) -> Color:
    if isinstance(value, tuple):
        return value
    s = value.lstrip("#")
    if len(s) == 3:
        s = "".join(c * 2 for c in s)
    return (int(s[0:2], 16) / 255.0, int(s[2:4], 16) / 255.0, int(s[4:6], 16) / 255.0)


@dataclass
class Part:
    positions: list[tuple[float, float, float]] = field(default_factory=list)
    normals: list[tuple[float, float, float]] = field(default_factory=list)
    indices: list[int] = field(default_factory=list)
    color: Color = (0.8, 0.8, 0.8)


def _rot_y(x: float, y: float, z: float, rad: float) -> tuple[float, float, float]:
    if rad == 0.0:
        return x, y, z
    c, s = math.cos(rad), math.sin(rad)
    return x * c + z * s, y, -x * s + z * c


def _rot_y_vec(x: float, y: float, z: float, rad: float) -> tuple[float, float, float]:
    return _rot_y(x, y, z, rad)


class MeshBuilder:
    def __init__(self, name: str = "mesh") -> None:
        self.name = name
        self.parts: list[Part] = []

    # ------------------------------------------------------------------ primitives
    def add_box(self, cx: float, cy: float, cz: float, w: float, h: float, d: float,
                color: str | Color, ry: float = 0.0) -> "MeshBuilder":
        """以 (cx,cy,cz) 为中心的盒子；h 沿 Y。"""
        c = hex_color(color)
        hx, hy, hz = w / 2.0, h / 2.0, d / 2.0
        rad = math.radians(ry)
        faces = [
            # (normal, 4 corners)
            ((0, 0, 1), [(-hx, -hy, hz), (hx, -hy, hz), (hx, hy, hz), (-hx, hy, hz)]),
            ((0, 0, -1), [(hx, -hy, -hz), (-hx, -hy, -hz), (-hx, hy, -hz), (hx, hy, -hz)]),
            ((1, 0, 0), [(hx, -hy, hz), (hx, -hy, -hz), (hx, hy, -hz), (hx, hy, hz)]),
            ((-1, 0, 0), [(-hx, -hy, -hz), (-hx, -hy, hz), (-hx, hy, hz), (-hx, hy, -hz)]),
            ((0, 1, 0), [(-hx, hy, hz), (hx, hy, hz), (hx, hy, -hz), (-hx, hy, -hz)]),
            ((0, -1, 0), [(-hx, -hy, -hz), (hx, -hy, -hz), (hx, -hy, hz), (-hx, -hy, hz)]),
        ]
        part = Part(color=c)
        for normal, corners in faces:
            base = len(part.positions)
            nx, ny, nz = _rot_y_vec(*normal, rad)
            for (x, y, z) in corners:
                rx, ry_, rz = _rot_y(x, y, z, rad)
                part.positions.append((round(cx + rx, 5), round(cy + ry_, 5), round(cz + rz, 5)))
                part.normals.append((round(nx, 5), round(ny, 5), round(nz, 5)))
            part.indices += [base, base + 1, base + 2, base, base + 2, base + 3]
        self.parts.append(part)
        return self

    def add_box_minmax(self, x0: float, y0: float, z0: float, x1: float, y1: float, z1: float,
                       color: str | Color) -> "MeshBuilder":
        return self.add_box((x0 + x1) / 2, (y0 + y1) / 2, (z0 + z1) / 2, abs(x1 - x0), abs(y1 - y0), abs(z1 - z0), color)

    def add_cylinder(self, cx: float, cy_bottom: float, cz: float, radius: float, height: float,
                     color: str | Color, segments: int = 16, top_radius: float | None = None) -> "MeshBuilder":
        c = hex_color(color)
        seg = max(6, int(segments))
        r_top = radius if top_radius is None else top_radius
        part = Part(color=c)
        # 侧面
        for i in range(seg):
            a0 = 2 * math.pi * i / seg
            a1 = 2 * math.pi * (i + 1) / seg
            x0, z0 = radius * math.cos(a0), radius * math.sin(a0)
            x1, z1 = radius * math.cos(a1), radius * math.sin(a1)
            xt0, zt0 = r_top * math.cos(a0), r_top * math.sin(a0)
            xt1, zt1 = r_top * math.cos(a1), r_top * math.sin(a1)
            base = len(part.positions)
            part.positions += [
                (round(cx + x0, 5), round(cy_bottom, 5), round(cz + z0, 5)),
                (round(cx + x1, 5), round(cy_bottom, 5), round(cz + z1, 5)),
                (round(cx + xt1, 5), round(cy_bottom + height, 5), round(cz + zt1, 5)),
                (round(cx + xt0, 5), round(cy_bottom + height, 5), round(cz + zt0, 5)),
            ]
            n0 = (math.cos(a0), 0.0, math.sin(a0))
            n1 = (math.cos(a1), 0.0, math.sin(a1))
            part.normals += [n0, n1, n1, n0]
            part.indices += [base, base + 1, base + 2, base, base + 2, base + 3]
        # 顶盖
        if r_top > 1e-6:
            base = len(part.positions)
            part.positions.append((round(cx, 5), round(cy_bottom + height, 5), round(cz, 5)))
            part.normals.append((0.0, 1.0, 0.0))
            for i in range(seg):
                a = 2 * math.pi * i / seg
                part.positions.append((round(cx + r_top * math.cos(a), 5), round(cy_bottom + height, 5), round(cz + r_top * math.sin(a), 5)))
                part.normals.append((0.0, 1.0, 0.0))
            for i in range(seg):
                part.indices += [base, base + 1 + (i + 1) % seg, base + 1 + i]
        # 底盖
        if radius > 1e-6:
            base = len(part.positions)
            part.positions.append((round(cx, 5), round(cy_bottom, 5), round(cz, 5)))
            part.normals.append((0.0, -1.0, 0.0))
            for i in range(seg):
                a = 2 * math.pi * i / seg
                part.positions.append((round(cx + radius * math.cos(a), 5), round(cy_bottom, 5), round(cz + radius * math.sin(a), 5)))
                part.normals.append((0.0, -1.0, 0.0))
            for i in range(seg):
                part.indices += [base, base + 1 + i, base + 1 + (i + 1) % seg]
        self.parts.append(part)
        return self

    # ------------------------------------------------------------------ export
    def to_glb(self) -> bytes:
        if not self.parts:
            raise ValueError("MeshBuilder 为空，至少需要一个几何体")
        bin_chunks: list[bytes] = []
        views: list[dict[str, Any]] = []
        accessors: list[dict[str, Any]] = []
        materials: list[dict[str, Any]] = []
        mat_index: dict[tuple[int, int, int], int] = {}
        primitives: list[dict[str, Any]] = []
        offset = 0

        def append_view(data: bytes, target: int) -> int:
            nonlocal offset
            pad = (-len(data)) % 4
            chunk = data + b"\x00" * pad
            views.append({"buffer": 0, "byteOffset": offset, "byteLength": len(data), "target": target})
            bin_chunks.append(chunk)
            offset += len(chunk)
            return len(views) - 1

        for part in self.parts:
            if not part.positions:
                continue
            n_vert = len(part.positions)
            pos_bytes = b"".join(struct.pack("<3f", *p) for p in part.positions)
            nrm_bytes = b"".join(struct.pack("<3f", *n) for n in part.normals)
            big = n_vert > 65535
            idx_fmt = "<I" if big else "<H"
            idx_bytes = b"".join(struct.pack(idx_fmt, i) for i in part.indices)
            v_pos = append_view(pos_bytes, 34962)
            v_nrm = append_view(nrm_bytes, 34962)
            v_idx = append_view(idx_bytes, 34963)
            xs, ys, zs = zip(*part.positions)
            acc_pos = len(accessors)
            accessors.append({"bufferView": v_pos, "componentType": 5126, "count": n_vert, "type": "VEC3",
                              "min": [min(xs), min(ys), min(zs)], "max": [max(xs), max(ys), max(zs)]})
            acc_nrm = len(accessors)
            accessors.append({"bufferView": v_nrm, "componentType": 5126, "count": n_vert, "type": "VEC3"})
            acc_idx = len(accessors)
            accessors.append({"bufferView": v_idx, "componentType": 5125 if big else 5123,
                              "count": len(part.indices), "type": "SCALAR"})
            key = tuple(int(round(c * 255)) for c in part.color)
            if key not in mat_index:
                mat_index[key] = len(materials)
                materials.append({
                    "name": f"mat_{len(materials)}",
                    "doubleSided": True,
                    "pbrMetallicRoughness": {
                        "baseColorFactor": [round(part.color[0], 4), round(part.color[1], 4), round(part.color[2], 4), 1.0],
                        "metallicFactor": 0.05,
                        "roughnessFactor": 0.82,
                    },
                })
            primitives.append({"attributes": {"POSITION": acc_pos, "NORMAL": acc_nrm},
                               "indices": acc_idx, "material": mat_index[key]})

        bin_data = b"".join(bin_chunks)
        gltf: dict[str, Any] = {
            "asset": {"version": "2.0", "generator": "HomeLens GLB Writer 0.2"},
            "scene": 0,
            "scenes": [{"name": self.name, "nodes": [0]}],
            "nodes": [{"name": self.name, "mesh": 0}],
            "meshes": [{"name": self.name, "primitives": primitives}],
            "materials": materials,
            "accessors": accessors,
            "bufferViews": views,
            "buffers": [{"byteLength": len(bin_data)}],
        }
        json_bytes = json.dumps(gltf, separators=(",", ":")).encode("utf-8")
        json_bytes += b" " * ((-len(json_bytes)) % 4)
        bin_padded = bin_data + b"\x00" * ((-len(bin_data)) % 4)
        total = 12 + 8 + len(json_bytes) + 8 + len(bin_padded)
        out = bytearray()
        out += struct.pack("<4sII", b"glTF", 2, total)
        out += struct.pack("<I4s", len(json_bytes), b"JSON") + json_bytes
        out += struct.pack("<I4s", len(bin_padded), b"BIN\x00") + bin_padded
        return bytes(out)

    def write(self, path: str) -> int:
        data = self.to_glb()
        with open(path, "wb") as f:
            f.write(data)
        return len(data)


def inspect_glb(data: bytes) -> dict[str, Any]:
    """校验 GLB 头部与 JSON 块，返回基础统计信息；非法时抛 ValueError。"""
    if len(data) < 20:
        raise ValueError("GLB 文件过短")
    magic, version, length = struct.unpack_from("<4sII", data, 0)
    if magic != b"glTF":
        raise ValueError("不是合法的 GLB（magic 应为 glTF）")
    if version != 2:
        raise ValueError(f"仅支持 glTF 2.0，收到版本 {version}")
    if length != len(data):
        raise ValueError("GLB 文件长度字段与实际大小不一致（文件可能被截断）")
    json_len, json_type = struct.unpack_from("<I4s", data, 12)
    if json_type != b"JSON":
        raise ValueError("GLB 首个块不是 JSON")
    try:
        gltf = json.loads(data[20:20 + json_len].decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise ValueError(f"GLB JSON 块无法解析：{exc}") from None
    tris = 0
    for mesh in gltf.get("meshes", []):
        for prim in mesh.get("primitives", []):
            idx = prim.get("indices")
            if idx is not None and idx < len(gltf.get("accessors", [])):
                tris += gltf["accessors"][idx].get("count", 0) // 3
    return {
        "version": version,
        "length": length,
        "nodes": [n.get("name", "") for n in gltf.get("nodes", [])],
        "meshes": len(gltf.get("meshes", [])),
        "materials": len(gltf.get("materials", [])),
        "triangles": tris,
        "generator": gltf.get("asset", {}).get("generator", ""),
    }


def merge_builders(builders: Iterable[MeshBuilder], name: str) -> MeshBuilder:
    out = MeshBuilder(name)
    for b in builders:
        out.parts.extend(b.parts)
    return out