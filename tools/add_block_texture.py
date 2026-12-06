#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Slimefun 材质包 —— 方块基底物品材质导入工具（自包含，不依赖 add_texture.py）

用途：把 PNG 图标作为「原版方块基底上的 Slimefun 机器/物品」导入。
参考实现：ANDROID_INTERFACE_FUEL
    - 基底: dispenser（原版方块）
    - 清单: data/itemdefs/dispenser.json，tail 为 {"type":"model","model":"block/dispenser"}
    - 条目: {"id":"ANDROID_INTERFACE_FUEL","model":"slimefun:slimefun/androids/android_interface_fuel"}
    - 模型: {"parent":"item/generated","textures":{"layer0":"slimefun:slimefun/androids/android_interface_fuel"}}
    - 图集: assets/minecraft/atlases/blocks.json 里注册 single 源

与通用脚本的区别：
    * 只需要给出原版基底 id，脚本会自动创建 data/itemdefs/<base>.json 与
      assets/minecraft/items/<base>.json；已有 generated:true 的清单则直接追加条目并重建产物。
    * 每次都会把贴图注册进 blocks 图集（去重，不改动已有条目顺序）。
    * 可选原版基底类型（--kind / 交互菜单）：
        block   方块模型 block/<id>（默认，含 piston / hopper 等例外）
        item    物品模型 item/<id>
        special 26.x 特殊模型，内置箱子/潜影盒/旗帜/床/头颅/conduit/装饰陶罐模板
        vanilla 原版完整定义，从客户端 jar 提取 model 节点，保留 select/tints 等特性
                （如 clock 的 64 帧表盘、firework_star 的染色）；可用 --jar 指定 jar
        custom  自定义路径（需配合 --tail）

用法（在任意目录执行均可，脚本自己定位材质包根目录）:

    python tools/add_block_texture.py                       # 交互式向导
    python tools/add_block_texture.py --base dispenser --addon slimefun --dir slimefun/items
    python tools/add_block_texture.py --base piston --kind block --addon slimefun --dir machines
    python tools/add_block_texture.py --base black_shulker_box --kind special --addon slimefun --dir items
    python tools/add_block_texture.py --base ender_chest --kind special --addon world_tast --dir item
    python tools/add_block_texture.py --base chiseled_bookshelf --kind custom \
        --tail block/chiseled_bookshelf --addon world_tast --dir item

图片放入 tools/import/，文件名 = Slimefun 物品 ID（大写字母/数字/下划线）。
请在终端里运行本脚本（双击若无控制台会直接报错退出）。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import traceback
import zipfile
from pathlib import Path

# ----------------------------------------------------------------- 常量与路径 --
SCRIPT_DIR = Path(__file__).resolve().parent
IMPORT_DIR = SCRIPT_DIR / "import"

MAX_NESTING = 250  # Minecraft(Gson) 物品定义嵌套上限 255，留余量

ID_RE = re.compile(r"^[A-Z][A-Z0-9_]*$")
BLOCK_ID_RE = re.compile(r"^[a-z][a-z0-9_]*$")
RESOURCE_SEG_RE = re.compile(r"^[a-z0-9._-]+$")
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
IMAGE_SUFFIXES = {".png"}
OTHER_IMAGE_SUFFIXES = {".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tga"}

GENERATED_PARENT = "item/generated"

# 26.x 由 minecraft:special 渲染的方块基底：不能简单写成 block/<id>
SPECIAL_BLOCKS = {
    "chest", "ender_chest", "trapped_chest",
    "bell", "conduit", "decorated_pot",
    "trident", "shield",
    "player_head", "zombie_head", "skeleton_skull", "wither_skeleton_skull",
    "creeper_head", "dragon_head", "piglin_head",
}
SPECIAL_SUFFIXES = (
    "_bed", "_banner", "_shulker_box", "_sign", "_hanging_sign",
    "_head", "_skull", "_chest",
)

# 少数原版方块的物品模型不是 block/<id>
TAIL_OVERRIDES = {
    "piston": "block/piston_inventory",
    "hopper": "item/hopper",
    "sticky_piston": "block/sticky_piston_inventory",
    "waxed_copper_block": "block/copper_block",
    "music_disc_11": "item/music_disc_11",
}

# 原版基底类型：block=方块模型 / item=物品模型 / special=26.x 特殊模型 /
# vanilla=从原版 jar 提取完整模型定义（保留 select/tints 等特性） / custom=自定义路径
BASE_KINDS = ("block", "item", "special", "vanilla", "custom")
KIND_LABELS = {
    "block": "方块模型 block/<id>",
    "item": "物品模型 item/<id>",
    "special": "26.x 特殊模型（箱子/潜影盒/旗帜/床/头颅等）",
    "vanilla": "原版完整定义（从 jar 提取，保留 select/tints，如 clock/firework_star）",
    "custom": "自定义模型路径（--tail）",
}

DYE_COLORS = (
    "white", "orange", "magenta", "light_blue", "yellow", "lime", "pink", "gray",
    "light_gray", "cyan", "purple", "blue", "brown", "green", "red", "black",
)

# 26.x special/composite 模板，取自原版 26.3 items/<id>.json 的 model 节点
_SPECIAL_TRANSFORMS = {
    "shulker": {
        "left_rotation": [1.0, 0.0, 0.0, 0.0],
        "right_rotation": [-0.0, -0.0, -0.0, 1.0],
        "scale": [0.9995, 0.9995, 0.9995],
        "translation": [0.5, 1.4995, 0.5],
    },
    "banner": {
        "left_rotation": [0.0, -0.0, 0.0, 1.0],
        "right_rotation": [0.0, 0.0, 0.0, 1.0],
        "scale": [0.6666667, -0.6666667, -0.6666667],
        "translation": [0.5, 0.0, 0.5],
    },
    "head": {
        "left_rotation": [1.0, 0.0, 0.0, -0.0],
        "right_rotation": [0.0, 0.0, 0.0, 1.0],
        "scale": [1.0, 1.0, 1.0],
        "translation": [0.5, 0.0, 0.5],
    },
    "bed_foot": {
        "left_rotation": [0.0, 0.0, 0.0, 1.0],
        "right_rotation": [0.0, 0.0, 0.0, 1.0],
        "scale": [1.0, 1.0, 1.0],
        "translation": [0.0, 0.0, 1.0],
    },
    "conduit": {
        "left_rotation": [0.0, 0.0, 0.0, 1.0],
        "right_rotation": [0.0, 0.0, 0.0, 1.0],
        "scale": [1.0, 1.0, 1.0],
        "translation": [0.5, 0.5, 0.5],
    },
}

HEAD_KINDS = {
    "player_head": ("player_head", None),
    "zombie_head": ("head", "zombie"),
    "skeleton_skull": ("head", "skeleton"),
    "wither_skeleton_skull": ("head", "wither_skeleton"),
    "creeper_head": ("head", "creeper"),
    "dragon_head": ("head", "dragon"),
    "piglin_head": ("head", "piglin"),
}

CHEST_TEXTURES = {
    "chest": "normal",
    "trapped_chest": "trapped",
    "ender_chest": "ender",
}


def special_tail(base: str) -> dict | None:
    """按原版 id 返回 26.x 的 special/composite tail；无内置模板时返回 None。"""
    if base in CHEST_TEXTURES:
        return {
            "type": "minecraft:special",
            "base": f"minecraft:item/{base}",
            "model": {
                "type": "minecraft:chest",
                "texture": f"minecraft:{CHEST_TEXTURES[base]}",
            },
        }

    if base.endswith("_shulker_box"):
        color = base[: -len("_shulker_box")]
        if color in DYE_COLORS:
            return {
                "type": "minecraft:special",
                "base": f"minecraft:item/{base}",
                "model": {
                    "type": "minecraft:shulker_box",
                    "texture": f"minecraft:shulker_{color}",
                },
                "transformation": _SPECIAL_TRANSFORMS["shulker"],
            }

    if base.endswith("_banner"):
        color = base[: -len("_banner")]
        if color in DYE_COLORS:
            return {
                "type": "minecraft:special",
                "base": "minecraft:item/template_banner",
                "model": {"type": "minecraft:banner", "color": color},
                "transformation": _SPECIAL_TRANSFORMS["banner"],
            }

    if base.endswith("_bed"):
        color = base[: -len("_bed")]
        if color in DYE_COLORS:
            return {
                "type": "minecraft:composite",
                "models": [
                    {"type": "minecraft:model", "model": f"minecraft:block/{color}_bed_head"},
                    {
                        "type": "minecraft:model",
                        "model": f"minecraft:block/{color}_bed_foot",
                        "transformation": _SPECIAL_TRANSFORMS["bed_foot"],
                    },
                ],
            }

    if base in HEAD_KINDS:
        model_type, kind = HEAD_KINDS[base]
        model: dict[str, str] = {"type": f"minecraft:{model_type}"}
        if kind is not None:
            model["kind"] = kind
        return {
            "type": "minecraft:special",
            "base": (
                "minecraft:item/dragon_head" if base == "dragon_head"
                else "minecraft:item/template_skull"
            ),
            "model": model,
            "transformation": _SPECIAL_TRANSFORMS["head"],
        }

    if base == "conduit":
        return {
            "type": "minecraft:special",
            "base": "minecraft:item/conduit",
            "model": {"type": "minecraft:conduit"},
            "transformation": _SPECIAL_TRANSFORMS["conduit"],
        }

    if base == "decorated_pot":
        return {
            "type": "minecraft:special",
            "base": "minecraft:item/decorated_pot",
            "model": {"type": "minecraft:decorated_pot"},
        }

    return None


OVERLAY_DIRS = (
    "overlay_1_21_6_plus",
    "overlay_26_1",
    "overlay_26_2",
)


# -------------------------------------------------------------------- 基础 IO --
class Pack:
    """材质包根目录的定位与读写。"""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.assets = root / "assets"
        self.itemdefs = root / "data" / "itemdefs"
        self.items_out = self.assets / "minecraft" / "items"
        self.atlas_file = self.assets / "minecraft" / "atlases" / "blocks.json"
        self.overlay_items = {
            name: root / name / "assets" / "minecraft" / "items" for name in OVERLAY_DIRS
        }

    @staticmethod
    def locate(start: Path) -> "Pack":
        for cand in (start, start.parent, start.parent.parent):
            if (cand / "assets").is_dir() and (cand / "data" / "itemdefs").is_dir():
                return Pack(cand)
        raise SystemExit(
            "[x] 找不到材质包根目录（需要同时存在 assets/ 与 data/itemdefs/）。\n"
            f"    已尝试: {start} 及其上两级目录\n"
            "    请把本脚本放在材质包根目录或其 tools/ 子目录里再运行。"
        )

    def addons(self) -> list[str]:
        names = sorted(p.name for p in self.assets.iterdir() if p.is_dir())
        return [n for n in names if n != "minecraft"] + (["minecraft"] if "minecraft" in names else [])

    def addon_stats(self, ns: str) -> tuple[int, int]:
        models = self.assets / ns / "models"
        textures = self.assets / ns / "textures"
        return (
            sum(1 for _ in models.rglob("*.json")) if models.is_dir() else 0,
            sum(1 for _ in textures.rglob("*.png")) if textures.is_dir() else 0,
        )

    def manifest_path(self, base: str) -> Path:
        return self.itemdefs / f"{base}.json"

    def load_manifest(self, base: str) -> dict:
        return json.loads(self.manifest_path(base).read_text(encoding="utf-8"))

    def save_manifest(self, base: str, data: dict) -> None:
        write_json(self.manifest_path(base), data)

    def id_owner_map(self) -> dict[str, list[str]]:
        owner: dict[str, list[str]] = {}
        for path in self.itemdefs.glob("*.json"):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                continue
            for entry in data.get("entries", []) or []:
                item_id = entry.get("id")
                if isinstance(item_id, str):
                    owner.setdefault(item_id, []).append(path.stem)
        return owner

    def model_file(self, ref: str) -> Path:
        ns, _, rel = ref.partition(":")
        return self.assets / (ns or "minecraft") / "models" / f"{rel}.json"

    def texture_file(self, ref: str) -> Path:
        ns, _, rel = ref.partition(":")
        return self.assets / (ns or "minecraft") / "textures" / f"{rel}.png"


def write_json(path: Path, data: dict) -> None:
    """仓库风格：2 空格缩进、CRLF、无 BOM、结尾无多余换行。"""
    text = json.dumps(data, indent=2, ensure_ascii=False).replace("\n", "\r\n")
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as fh:
        fh.write(text)


def write_json_compact(path: Path, data: dict) -> None:
    """单行紧凑模型 JSON。"""
    text = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as fh:
        fh.write(text)


def save_atlas(pack: Pack, refs: list[str]) -> list[str]:
    """把贴图引用作为 single 源追加到 blocks 图集（已存在则跳过）。"""
    path = pack.atlas_file
    if path.exists():
        data = json.loads(path.read_text(encoding="utf-8"))
        sources = data.get("sources")
        if not isinstance(sources, list):
            raise SystemExit(f"[x] 图集格式异常：{path} 没有 sources 数组")
    else:
        # 有些包没有自带图集文件，直接新建即可（MC 会合并各包的 atlas 源）
        sources = []
        path.parent.mkdir(parents=True, exist_ok=True)
        print(f"  [图集] 未找到 {path.relative_to(pack.root).as_posix()}，将新建")

    existing = {
        s.get("resource") for s in sources
        if isinstance(s, dict) and s.get("type") == "single"
    }
    added: list[str] = []
    for ref in dict.fromkeys(refs):
        if ref not in existing:
            sources.append({"type": "single", "resource": ref})
            existing.add(ref)
            added.append(ref)

    if added:
        body = ",\n".join(
            "    " + json.dumps(s, ensure_ascii=False, separators=(",", ":"))
            for s in sources
        )
        text = ('{\n  "sources":[\n' + body + ']}').replace("\n", "\r\n")
        with open(path, "w", encoding="utf-8", newline="") as fh:
            fh.write(text)
    return added


# --------------------------------------------------------- 物品定义渲染（核心） --
def depth(node) -> int:
    if isinstance(node, dict):
        return 1 + max((depth(v) for v in node.values()), default=0)
    if isinstance(node, list):
        return 1 + max((depth(v) for v in node), default=0)
    return 1


def snbt_variants(item_id: str) -> list[str]:
    inner = '{"slimefun:slimefun_item":"%s"}' % item_id
    return [
        '{PublicBukkitValues:%s}' % inner,
        "{PublicBukkitValues:'%s'}" % inner,
    ]


def entry_model_node(entry: dict) -> dict:
    on_true = entry.get("on_true")
    return on_true if isinstance(on_true, dict) else {"type": "model", "model": entry["model"]}


def build_select(entries: list[dict], fallback) -> dict:
    return {
        "type": "minecraft:select",
        "property": "minecraft:component",
        "component": "minecraft:custom_data",
        "cases": [
            {"when": snbt_variants(e["id"]), "model": entry_model_node(e)} for e in entries
        ],
        "fallback": fallback,
    }


def build_chain(entries: list[dict], tail) -> dict:
    node = tail
    for entry in reversed(entries):
        node = {
            "type": "minecraft:condition",
            "property": "minecraft:component",
            "predicate": "minecraft:custom_data",
            "value": {"PublicBukkitValues": {"slimefun:slimefun_item": entry["id"]}},
            "on_false": node,
            "on_true": entry_model_node(entry),
        }
    return node


def render_item_definition(entries: list[dict], tail) -> tuple[dict, str]:
    structure = "chain" if len(entries) + 3 + depth(tail) <= MAX_NESTING else "select"
    model = build_select(entries, tail) if structure == "select" else build_chain(entries, tail)
    return {"model": model}, structure


def manifest_entries(manifest: dict) -> list[dict]:
    entries = manifest.get("entries")
    return entries if isinstance(entries, list) else []


def extract_tail(doc: dict) -> dict | None:
    """从已有物品定义产物中取回 fallback/tail，供 overlay 同步时保留原视觉。"""
    node = doc.get("model") if isinstance(doc, dict) else None
    if not isinstance(node, dict):
        return None
    if isinstance(node.get("fallback"), dict):
        return node["fallback"]
    current = node
    for _ in range(MAX_NESTING):
        # 只穿过本脚本生成的 Slimefun ID 条件链；其他条件（如 26.x 特殊模型）
        # 是 tail 本身，必须原样保留
        if not (
            current.get("type") == "minecraft:condition"
            and current.get("property") == "minecraft:component"
            and current.get("predicate") == "minecraft:custom_data"
        ):
            return current
        nxt = current.get("on_false")
        if not isinstance(nxt, dict):
            return current
        current = nxt
    return current


def rebuild_outputs(pack: Pack, base: str) -> list[str]:
    """重建主产物；已存在的 overlay 文件按各自原 tail 同步新条目。"""
    manifest = pack.load_manifest(base)
    entries = manifest_entries(manifest)
    tail = manifest.get("tail")
    if not isinstance(tail, dict):
        raise SystemExit(f"[x] 清单 {base}.json 缺少 tail，无法重建产物")

    logs: list[str] = []
    doc, structure = render_item_definition(entries, tail)
    out = pack.items_out / f"{base}.json"
    write_json(out, doc)
    logs.append(f"{out.relative_to(pack.root).as_posix()} ({structure}, {len(entries)} 条目)")

    for name, target_dir in pack.overlay_items.items():
        target = target_dir / f"{base}.json"
        if not target.exists():
            continue
        try:
            old_doc = json.loads(target.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError) as exc:
            logs.append(f"[!] {name} 的 {base}.json 解析失败，已跳过：{exc}")
            continue
        ov_tail = extract_tail(old_doc)
        if ov_tail is None:
            logs.append(f"[!] {name} 的 {base}.json 找不到 tail，已跳过")
            continue
        ov_doc, ov_structure = render_item_definition(entries, ov_tail)
        write_json(target, ov_doc)
        logs.append(
            f"{target.relative_to(pack.root).as_posix()} ({ov_structure}, {len(entries)} 条目)"
        )
    return logs


def product_is_stale(pack: Pack, base: str) -> bool:
    """产物缺失，或清单里的条目还没写进产物 -> 需要重建（可修复中途失败残留）。"""
    path = pack.items_out / f"{base}.json"
    if not path.exists():
        return True
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return True
    for entry in manifest_entries(pack.load_manifest(base)):
        item_id = entry.get("id")
        if isinstance(item_id, str) and item_id not in text:
            return True
    return False


# ------------------------------------------------------------------- 菜单 UI --
def ask(prompt: str, default: str | None = None) -> str:
    if sys.stdin is None:
        raise SystemExit("[x] 当前环境没有标准输入，请在 PowerShell / cmd 里运行本脚本。")
    while True:
        try:
            raw = input(prompt).strip()
        except (EOFError, KeyboardInterrupt):
            print("\n已取消。")
            sys.exit(1)
        except (RuntimeError, OSError) as exc:
            raise SystemExit(f"[x] 无法读取输入：{exc}\n    请在终端里运行脚本。")
        raw = raw.lstrip("\ufeff").strip()
        if raw.lower() in {"q", "quit", "exit"}:
            print("已取消。")
            sys.exit(1)
        if not raw:
            if default is not None:
                return default
            print("  [!] 不能为空，请重新输入（q 退出）")
            continue
        return raw


def print_menu(title: str, options: list[str], columns: int = 1, extra: str | None = None) -> None:
    print(title)
    width = max((len(o) for o in options), default=0) + 4
    for idx, opt in enumerate(options, 1):
        cell = f"  {idx:>3}) {opt}"
        print(cell.ljust(width), end="\n" if (columns <= 1 or idx % columns == 0) else "")
    if columns > 1 and len(options) % columns:
        print()
    if extra:
        print(f"  {extra}")


def ask_index(prompt: str, options: list[str]) -> str:
    while True:
        raw = ask(prompt)
        if raw.isdigit() and 1 <= int(raw) <= len(options):
            return options[int(raw) - 1]
        for opt in options:
            if opt.lower() == raw.lower():
                return opt
        print(f"  [!] 无效选择 {raw!r}：请输入 1-{len(options)} 的序号或完整名称（q 退出）")


def choose_addon(pack: Pack) -> str:
    addons = pack.addons()
    if not addons:
        raise SystemExit("[x] assets/ 下没有任何附属目录，无法继续")
    rows = []
    for ns in addons:
        models, tex = pack.addon_stats(ns)
        tag = "（原版命名空间）" if ns == "minecraft" else ""
        rows.append(f"{ns:<20} models {models:>5} / textures {tex:>5}{tag}")
    print_menu("\n可用附属：", rows)
    return addons[rows.index(ask_index("选择附属序号: ", rows))]


# --------------------------------------------------------------- 输入与路径校验 --
def scan_imports() -> tuple[list[tuple[Path, str]], list[str]]:
    ok: list[tuple[Path, str]] = []
    problems: list[str] = []
    seen: dict[str, Path] = {}
    files = sorted(p for p in IMPORT_DIR.rglob("*") if p.is_file() and not p.name.startswith("."))
    for path in files:
        suffix = path.suffix.lower()
        if suffix in OTHER_IMAGE_SUFFIXES:
            problems.append(f"{path.name}: 不是 PNG（{suffix}），请先另存为 .png")
            continue
        if suffix not in IMAGE_SUFFIXES:
            problems.append(f"{path.name}: 忽略非图片文件")
            continue
        item_id = path.stem.strip().upper()
        if path.stem.strip() != item_id:
            problems.append(f"{path.name}: 文件名已自动转为大写 -> {item_id}")
        if not ID_RE.match(item_id):
            problems.append(f"{path.name}: 物品 ID 不规范 -> {item_id}，需以字母开头且只含 A-Z/0-9/_，已跳过")
            continue
        with open(path, "rb") as fh:
            if fh.read(8) != PNG_MAGIC:
                problems.append(f"{path.name}: 文件头不是 PNG（可能损坏或改了后缀），已跳过")
                continue
        if item_id in seen:
            problems.append(f"{path.name}: 与 {seen[item_id].name} 对应同一个 ID {item_id}，已跳过")
            continue
        seen[item_id] = path
        ok.append((path, item_id))
    return ok, problems


def path_segments(path: str) -> list[str]:
    return [seg for seg in (s.strip() for s in path.replace("\\", "/").split("/")) if seg]


def is_valid_path(path: str) -> bool:
    segments = path_segments(path)
    return bool(segments) and all(
        RESOURCE_SEG_RE.match(seg) and seg not in {".", ".."} for seg in segments
    )


def normalize_resource_dir(raw: str) -> tuple[str | None, str | None]:
    text = (raw or "").replace("\\", "/").lower()
    if ":" in text:
        text = text.rsplit(":", 1)[1]
    segments = path_segments(text)
    if not segments:
        return None, "为空"
    bad = [seg for seg in segments if not (RESOURCE_SEG_RE.match(seg) and seg not in {".", ".."})]
    if bad:
        return None, "含非法路径段 " + "、".join(repr(seg) for seg in bad)
    return "/".join(segments), None


def ref_problem(ref: str) -> str | None:
    ns, _, path = ref.partition(":")
    if not RESOURCE_SEG_RE.match(ns):
        return f"命名空间 {ns!r} 不合法（只能小写字母 / 数字 / . _ -）"
    if not path:
        return f"资源路径为空（引用 {ref!r}）"
    bad = [seg for seg in path.split("/") if not (RESOURCE_SEG_RE.match(seg) and seg not in {".", ".."})]
    if bad:
        return "路径段 " + "、".join(repr(seg) for seg in bad) + " 不合法（只能小写字母 / 数字 / . _ -）"
    return None


def default_resource_dir(pack: Pack, ns: str) -> str:
    counter: dict[str, int] = {}
    root = pack.assets / ns / "models"
    if root.is_dir():
        for path in root.rglob("*.json"):
            try:
                node = json.loads(path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                continue
            if node.get("parent") != GENERATED_PARENT:
                continue
            rel = path.relative_to(root).with_suffix("").as_posix()
            parent_dir = rel.rpartition("/")[0] or "item"
            if not is_valid_path(parent_dir) or parent_dir.split("/")[-1] == "trims":
                continue
            counter[parent_dir] = counter.get(parent_dir, 0) + 1
    if not counter:
        return "item"
    return max(counter.items(), key=lambda kv: (kv[1], -len(kv[0])))[0]


def resource_dir_options(pack: Pack, ns: str) -> list[tuple[str, int]]:
    """列出该附属已有的资源子目录及文件数（models + textures，按数量排序）。"""
    counter: dict[str, int] = {}
    roots = (
        (pack.assets / ns / "models", ".json"),
        (pack.assets / ns / "textures", ".png"),
    )
    for root, suffix in roots:
        if not root.is_dir():
            continue
        for path in root.rglob("*" + suffix):
            rel = path.relative_to(root).with_suffix("").as_posix()
            directory = rel.rpartition("/")[0] or "item"
            if not is_valid_path(directory):
                continue
            counter[directory] = counter.get(directory, 0) + 1
    return sorted(counter.items(), key=lambda kv: (-kv[1], kv[0]))


def ask_resource_dir(pack: Pack, ns: str) -> str:
    options = resource_dir_options(pack, ns)
    default = default_resource_dir(pack, ns)

    print(f"\n已有资源子目录（{ns}，共 {len(options)} 个，按文件数排序）:")
    if options:
        width = min(max(len(f"{d} ({c})") for d, c in options) + 8, 76)
        columns = 2 if width <= 44 else 1
        for idx, (directory, count) in enumerate(options, 1):
            marker = "  <-推荐" if directory == default else ""
            cell = f"  {idx:>3}) {directory} ({count}){marker}"
            print(cell.ljust(width), end="\n" if (columns == 1 or idx % columns == 0) else "")
        if columns == 2 and len(options) % columns:
            print()
    else:
        print("  （该附属还没有任何 models/textures 子目录）")
    print("    0) 自己输入新目录（回车也用推荐值）")

    while True:
        raw = ask(f"\n选择序号 / 输入新目录（回车使用 {default}，q 退出）: ", default=default)
        if raw.isdigit():
            number = int(raw)
            if number == 0:
                raw = ask(f"新目录名（回车使用 {default}）: ", default=default)
            elif 1 <= number <= len(options):
                return options[number - 1][0]
            else:
                print(f"  [!] 序号超出范围：请 1-{len(options)}，或 0 自己输入")
                continue
        if ":" in raw:
            print("  [!] 不要带命名空间前缀，脚本会自动加")
        resource_dir, err = normalize_resource_dir(raw)
        if resource_dir is not None:
            return resource_dir
        print(f"  [!] 子目录{err}：只能用小写字母 / 数字 / . _ - 并用 / 分层（q 退出）")


def is_special_block(base: str) -> bool:
    return base in SPECIAL_BLOCKS or any(base.endswith(suffix) for suffix in SPECIAL_SUFFIXES)


def base_id_problem(base: str, kind: str) -> str | None:
    if not BLOCK_ID_RE.match(base):
        return "只能含小写字母 / 数字 / 下划线，且以字母开头"
    if kind == "block" and is_special_block(base):
        return "该方块在 26.x 使用 special 模型；请选择 special 类型或换普通方块基底"
    if kind == "special" and special_tail(base) is None:
        return "没有内置 special 模板；支持：箱子 / 潜影盒 / 旗帜 / 床 / 头颅 / conduit / 装饰陶罐"
    return None


def choose_base_kind() -> str:
    rows = [f"{k:8} {KIND_LABELS[k]}" for k in BASE_KINDS]
    print_menu("\n选择原版基底类型：", rows)
    answer = ask("选择序号或类型名（回车使用 block，q 退出）: ", default="block")
    if answer.isdigit() and 1 <= int(answer) <= len(BASE_KINDS):
        return BASE_KINDS[int(answer) - 1]
    if answer.lower() in BASE_KINDS:
        return answer.lower()
    print("  [!] 无效选择，使用默认 block")
    return "block"


def ask_block_id(kind: str) -> str:
    while True:
        base = ask("\n原版基底 id（如 dispenser / black_shulker_box / player_head）: ").strip()
        problem = base_id_problem(base, kind)
        if problem is None:
            return base
        print(f"  [!] {problem}")


def normalize_tail_ref(raw: str) -> str:
    text = raw.strip().replace("\\", "/")
    if text.startswith("minecraft:"):
        text = text.split(":", 1)[1]
    return text.strip("/")


def find_vanilla_jar(pack: Pack, explicit: str | None) -> Path | None:
    """定位原版客户端 jar：优先 --jar，其次在版本目录与父级自动查找。"""
    if explicit:
        path = Path(explicit).expanduser()
        if not path.is_file():
            raise SystemExit(f"[x] --jar 指定的文件不存在：{path}")
        return path

    roots = [pack.root.parent, pack.root.parent.parent, pack.root]
    for root in roots:
        if not root.is_dir():
            continue
        candidates = [
            p for p in root.glob("*.jar")
            if "sources" not in p.name.lower() and "natives" not in p.name.lower()
        ]
        candidates.sort(key=lambda p: (p.stem != root.name, len(p.name)))
        for jar in candidates:
            try:
                with zipfile.ZipFile(jar) as zf:
                    if "assets/minecraft/items/clock.json" in zf.namelist():
                        return jar
            except (OSError, zipfile.BadZipFile):
                continue
    return None


def vanilla_tail(base: str, jar_path: Path | None) -> dict:
    """从原版 jar 的 items/<base>.json 提取完整 model 节点作为 tail。"""
    if jar_path is None:
        raise SystemExit(
            "[x] vanilla 类型需要原版客户端 jar，未能自动定位。\n"
            "    请用 --jar <客户端.jar> 显式指定。"
        )
    member = f"assets/minecraft/items/{base}.json"
    try:
        with zipfile.ZipFile(jar_path) as zf:
            if member not in zf.namelist():
                raise SystemExit(f"[x] jar 中找不到 {member}，无法提取原版定义")
            doc = json.loads(zf.read(member).decode("utf-8"))
    except (OSError, zipfile.BadZipFile, json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise SystemExit(f"[x] 读取原版 jar 失败：{exc}")
    model = doc.get("model")
    if not isinstance(model, dict):
        raise SystemExit(f"[x] {member} 缺少合法的 model 节点")
    return model


def build_tail(base: str, kind: str, custom_tail: str | None, jar_path: Path | None = None) -> dict:
    """按基底类型构造 tail 节点，支持多种模型类型。"""
    if kind == "vanilla":
        return vanilla_tail(base, jar_path)

    if kind == "special":
        tail = special_tail(base)
        if tail is None:
            raise SystemExit(f"[x] {base} 没有内置 special 模板，请换基底或改用 custom 类型")
        return tail

    if custom_tail:
        ref = normalize_tail_ref(custom_tail)
    elif kind == "item":
        ref = f"item/{base}"
    else:
        ref = TAIL_OVERRIDES.get(base, f"block/{base}")

    problem = ref_problem(f"minecraft:{ref}")
    if problem is not None:
        raise SystemExit(f"[x] tail 模型引用不合法：{problem}")
    return {"type": "model", "model": ref}


def tail_label(tail: dict) -> str:
    """给日志用的简短 tail 描述。"""
    model = tail.get("model")
    if isinstance(model, str):
        return model
    kind = str(tail.get("type", "unknown"))
    if isinstance(model, dict):
        return f"{kind}/{model.get('type', '')}"
    return kind


def ensure_base_manifest(pack: Pack, base: str, tail: dict) -> bool:
    """确保基底清单存在；返回 True 表示本次新建了清单。"""
    path = pack.manifest_path(base)
    if path.exists():
        manifest = pack.load_manifest(base)
        if manifest.get("generated") is not True:
            raise SystemExit(
                f"[x] 基底 {base} 的清单是 generated:false（手工维护），拒绝写入；"
                "请换一个 generated:true 的基底。"
            )
        if not isinstance(manifest.get("tail"), dict):
            manifest["tail"] = tail
            pack.save_manifest(base, manifest)
        return False
    manifest = {
        "base": base,
        "generated": True,
        "entries": [],
        "tail": tail,
    }
    pack.save_manifest(base, manifest)
    return True


# ---------------------------------------------------------------------- 生成 --
class Report:
    def __init__(self) -> None:
        self.created: list[str] = []
        self.updated: list[str] = []
        self.skipped: list[str] = []
        self.failed: list[str] = []
        self.lines: list[str] = []

    def add(self, kind: str, text: str) -> None:
        getattr(self, kind).append(text)
        self.lines.append(text)

    def note(self, text: str) -> None:
        self.lines.append(text)

    def summary(self) -> str:
        return (
            f"新增 {len(self.created)} / 更新 {len(self.updated)} / "
            f"跳过 {len(self.skipped)} / 失败 {len(self.failed)}"
        )


def read_layer0(model_path: Path) -> str | None:
    try:
        node = json.loads(model_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None
    textures = node.get("textures")
    if isinstance(textures, dict) and isinstance(textures.get("layer0"), str):
        return textures["layer0"]
    return None


def existing_texture_ref(pack: Pack, entry: dict) -> str:
    ref = entry["model"]
    model_path = pack.model_file(ref)
    if model_path.exists():
        layer0 = read_layer0(model_path)
        if layer0:
            return layer0
    return ref


def generate(
    pack: Pack,
    ns: str,
    base: str,
    items: list[tuple[Path, str]],
    resource_dir: str,
    report: Report,
    atlas_refs: list[str],
) -> bool:
    manifest = pack.load_manifest(base)
    entries = manifest_entries(manifest)
    index = {e.get("id"): e for e in entries}
    owners = pack.id_owner_map()
    changed = False
    appended = 0

    for png, item_id in items:
        elsewhere = [b for b in owners.get(item_id, []) if b != base]
        if elsewhere:
            report.add(
                "skipped",
                f"[跳过] {item_id}: 已在基底 {', '.join(elsewhere)} 中注册；"
                "如需换图请到原基底重导",
            )
            continue

        entry = index.get(item_id)
        if entry and isinstance(entry.get("model"), str):
            model_ref = entry["model"]
            tex_ref = existing_texture_ref(pack, entry)
            action = "更新"
        else:
            ref = f"{ns}:{resource_dir}/{item_id.lower()}"
            problem = ref_problem(ref)
            if problem:
                report.add("failed", f"[失败] {item_id}: {problem}，未写入任何文件")
                continue
            model_ref = tex_ref = ref
            action = "新增"

        tex_path = pack.texture_file(tex_ref)
        tex_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(png, tex_path)

        model_path = pack.model_file(model_ref)
        model_state = "已存在"
        if not model_path.exists():
            write_json_compact(model_path, {"parent": GENERATED_PARENT, "textures": {"layer0": tex_ref}})
            model_state = "已创建"
        else:
            layer0 = read_layer0(model_path)
            if layer0 and layer0 != tex_ref:
                report.add(
                    "skipped",
                    f"[!] {item_id}: 模型 {model_ref} 的 layer0 指向 {layer0}，"
                    f"贴图已写到 {tex_path.name}；如需生效请手动改模型",
                )

        if not entry:
            entries.append({"id": item_id, "model": model_ref})
            index[item_id] = entries[-1]
            owners.setdefault(item_id, []).append(base)
            changed = True
            appended += 1

        atlas_refs.append(tex_ref)
        report.add(
            "created" if action == "新增" else "updated",
            f"[{action}] {item_id}\n"
            f"       模型: {model_path.relative_to(pack.root).as_posix()}（{model_state}）\n"
            f"       贴图: {tex_path.relative_to(pack.root).as_posix()}",
        )

    if changed:
        pack.save_manifest(base, manifest)
        report.note(f"[清单] data/itemdefs/{base}.json 追加 {appended} 条（共 {len(entries)} 条）")
    return changed


# ----------------------------------------------------------------------- main --
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="导入方块基底的 Slimefun 物品图标（PNG 以物品 ID 命名）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "示例:\n"
            "  python tools/add_block_texture.py\n"
            "  python tools/add_block_texture.py --base dispenser --addon slimefun --dir slimefun/items\n"
            "  python tools/add_block_texture.py --base black_shulker_box --kind special --addon slimefun\n"
            "  python tools/add_block_texture.py --base hopper --kind item --addon slimefun\n"
            "  python tools/add_block_texture.py --base clock --kind vanilla --addon slimefun\n"
            "  python tools/add_block_texture.py --base firework_star --kind vanilla --addon slimefun\n"
            "  python tools/add_block_texture.py --base piston --tail block/piston_inventory --addon slimefun\n"
        ),
    )
    parser.add_argument("--base", help="原版基底 id，如 dispenser / black_shulker_box / player_head")
    parser.add_argument("--kind", choices=BASE_KINDS,
                        help="原版基底类型（默认 block）；交互模式下会询问")
    parser.add_argument("--addon", help="附属命名空间（跳过交互选择）")
    parser.add_argument("--dir", dest="resource_dir", help="新条目资源子目录，如 slimefun/items")
    parser.add_argument("--tail", help="自定义 tail 模型引用；可覆盖 block/item 类型的默认路径")
    parser.add_argument("--jar", help="原版客户端 jar 路径（--kind vanilla 用；默认自动查找版本目录）")
    parser.add_argument("--no-pause", action="store_true", help="结束后不停留（自动化/脚本调用）")
    args = parser.parse_args(argv)

    pack = Pack.locate(SCRIPT_DIR)
    print(f"材质包根目录: {pack.root}")

    try:
        IMPORT_DIR.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise SystemExit(f"[x] 无法创建导入目录 {IMPORT_DIR}: {exc}")
    print(f"导入目录: {IMPORT_DIR}")

    items, problems = scan_imports()
    if problems:
        print("\n导入检查：")
        for line in problems:
            print(f"  [!] {line}")
    if not items:
        print(
            "\n[x] 没有可用的 PNG。请把图片按物品 ID 命名后放入：\n"
            f"    {IMPORT_DIR}\n"
            "    例如: PORTABLE_CRAFTER.png（只允许 A-Z / 0-9 / 下划线）"
        )
        return 1
    print(f"\n识别到 {len(items)} 张待导入图片：{', '.join(item_id for _, item_id in items)}")

    ns = args.addon or choose_addon(pack)
    if ns not in pack.addons():
        raise SystemExit(f"[x] 无此附属: {ns}（可选: {', '.join(pack.addons())}）")

    kind = args.kind or choose_base_kind()
    base = args.base or ask_block_id(kind)
    problem = base_id_problem(base, kind)
    if problem is not None:
        raise SystemExit(f"[x] 原版基底 id {base!r} 不可用：{problem}")

    jar_path = find_vanilla_jar(pack, args.jar) if kind == "vanilla" else None
    if kind == "vanilla" and jar_path is not None:
        print(f"  原版 jar: {jar_path}")
    tail = build_tail(base, kind, args.tail, jar_path)
    tail_desc = tail_label(tail)

    created_manifest = ensure_base_manifest(pack, base, tail)
    if created_manifest:
        print(f"\n[新建基底] data/itemdefs/{base}.json（类型 {kind}，tail = {tail_desc}）")

    manifest = pack.load_manifest(base)
    existing_ids = {e.get("id") for e in manifest_entries(manifest)}
    packed_ids = {item_id for _, item_id in items}
    resource_dir: str | None = None
    if args.resource_dir is not None:
        resource_dir, err = normalize_resource_dir(args.resource_dir)
        if resource_dir is None:
            raise SystemExit(
                f"[x] --dir 子目录{err}\n"
                f"    只能用小写字母 / 数字 / . _ - 并用 / 分层，例如: --dir {ns}/items"
            )
    if resource_dir is None and packed_ids - existing_ids:
        resource_dir = ask_resource_dir(pack, ns)
    if resource_dir is None:
        resource_dir = default_resource_dir(pack, ns)

    print(
        f"\n执行生成 -> 附属 {ns} / 原版基底 {base} ({kind}) / tail {tail_desc} / 子目录 {resource_dir}"
    )
    report = Report()
    atlas_refs: list[str] = []
    changed = generate(pack, ns, base, items, resource_dir, report, atlas_refs)
    for line in report.lines:
        print(f"  {line}")

    added = save_atlas(pack, atlas_refs)
    if added:
        print(f"\n图集注册：blocks.json 新增 {len(added)} 条 single 源")
    else:
        print("\n图集注册：无新增（贴图引用均已存在）")

    product_path = pack.items_out / f"{base}.json"
    stale = product_is_stale(pack, base)
    needs_rebuild = changed or created_manifest or stale
    if needs_rebuild:
        reason = (
            "新增条目" if changed else
            "新建基底" if created_manifest else
            "产物与清单不一致（含产物缺失）"
        )
        print(f"\n重建物品定义（{reason}）：")
        for line in rebuild_outputs(pack, base):
            print(f"  [ok] {line}")
        if not product_path.exists():
            raise SystemExit(f"[x] 产物仍未生成：{product_path}")
        print(f"  [ok] 产物路径: {product_path.relative_to(pack.root).as_posix()}")
    else:
        print(f"\n清单无新增条目（仅更新贴图），沿用已有产物："
              f"{product_path.relative_to(pack.root).as_posix()}")

    if report.skipped:
        print(
            "\n[!] 有条目被跳过：跨基底重复的 ID 不会写进本基底，"
            "这些物品不会从这个方块基底取材质。请检查上面的跳过原因。"
        )
    print(f"\n完成：{report.summary()}")
    print("游戏内按 F3+T 重载资源（或重启客户端）即可看到变化。")
    return 1 if report.failed else 0


def run(argv: list[str]) -> int:
    try:
        return main(argv)
    except SystemExit as exc:
        if isinstance(exc.code, str):
            print(exc.code, file=sys.stderr)
            return 1
        return int(exc.code or 0)
    except KeyboardInterrupt:
        print("\n已中断。")
        return 130
    except Exception:
        print("\n[x] 运行出错，以下是详细信息：", file=sys.stderr)
        traceback.print_exc()
        return 1


def cli(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    try:
        return run(argv)
    finally:
        if (
            os.name == "nt"
            and "--no-pause" not in argv
            and sys.stdin is not None
            and getattr(sys.stdin, "isatty", lambda: False)()
        ):
            try:
                input("\n按回车键关闭窗口 ...")
            except (EOFError, KeyboardInterrupt, OSError):
                pass


if __name__ == "__main__":
    sys.exit(cli())
