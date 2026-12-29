"""一条命令跑完「新模型 → 可运行的 Max 脚本」。

用法：
    python tools/run_model.py "C:/Users/Administrator/Desktop/test3"
    python tools/run_model.py "D:/models/xxx" --height 160 --min-weight 0
    python tools/run_model.py "D:/models/xxx" --drop-guides   # 不导出辅助骨骼
    python tools/run_model.py "D:/models/xxx" --physics        # 同时生成物理刚体/关节代理（默认关）
    python tools/run_model.py "D:/models/xxx" --no-skin-enhance # 关闭附加的关节、衣袖和硬饰件蒙皮处理
    python tools/run_model.py "D:/models/xxx" --overwrite      # 允许替换来自其他目录的同名模型导出

它做四件事：
  1. 在给定目录里找 .pmx（多个时报错让你指定）；
  2. 按身高自动算 scale（默认 160cm，可用 --height 改）；
  3. 导出到 test_runs/<模型名>/（OBJ / MTL / textures / bones / limbs / ...）；
  4. 生成 mmd2max_run.ms（只生成、不启动 Max），并打印一份体检摘要：
     骨骼数、Biped 映射、手指数量、脊柱节数、材质/贴图、裙骨/头发骨规模。

导出完成时写一份 mmd2max_export.json，供 GUI 在生成脚本或装配前核对。
旧版目录没有此记录，可直接重新导出。同一源文件重复导出不需要额外开关。
若同名导出来自另一个路径，请另设 MMD2MAX_APP_DIR 或确认覆盖后加 --overwrite。

摘要里这几项是「换模型最容易翻车」的地方，先看它们再跑 Max：
  - 手指 3 指还是 5 指（决定 Biped 建几根指头）
  - 脊柱节数（决定 createNew 的 spineLinks）
  - 材质数与带贴图数（决定会不会一片灰）
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from mmd2max import app_paths, console, export_obj, semantic          # noqa: E402
from mmd2max.pmx import PMXError, load_pmx                  # noqa: E402


EXPORT_RECORD = "mmd2max_export.json"
EXPORT_SETTINGS = ("scale", "min_weight", "humanoid_only", "filter_useless",
                   "accessory_parent", "keep_guides", "clavicle_trim_cm", "enhance_skin")
_INPUTS = (".obj", ".mtl", "_bones.tsv", "_weights.tsv", "_meta.tsv", "_biped_map.tsv",
           "_limbs.tsv", "_widths.tsv", "_physics.tsv", "_morphs.tsv", "_sdef.tsv",
           "_joint_blend.tsv", "_knee_poses.tsv")


def file_digest(path: Path, *, model_obj: bool = False) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        # Windows 的 Model.obj 与装配副本 model.obj 是同一文件。生成脚本时
        # obj_run 会把首行 Model.mtl 统一写为 model.mtl，仅此处允许大小写变化。
        if model_obj:
            line = stream.readline(1024)
            digest.update(line.lower() if line.strip().lower() == b"mtllib model.mtl" else line)
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _origin(source: Path) -> str:
    # 两个目录可能有同名甚至逐字相同的 PMX，引用的贴图却不同。只记录路径摘要。
    return hashlib.sha256(os.fsencode(os.path.normcase(source.resolve()))).hexdigest()


def _inputs_digest(outdir: Path, stem: str) -> str:
    files = (file_digest(outdir / (stem + ext), model_obj=ext == ".obj" and stem.casefold() == "model")
             for ext in _INPUTS)
    return hashlib.sha256("".join(files).encode("ascii")).hexdigest()


def _record(outdir: Path) -> dict:
    try:
        data = json.loads((outdir / EXPORT_RECORD).read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def different_source(source: Path, outdir: Path) -> bool:
    """只有记录能确定来源不同才询问覆盖。旧目录可直接重新导出。"""
    origin = _record(outdir).get("origin")
    return origin is not None and origin != _origin(source)


def child_env() -> dict:
    """子进程可能换工作目录，显式传入的相对产物根只应解析一次。"""
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    if env.get(app_paths.APP_DIR_ENV, "").strip():
        env[app_paths.APP_DIR_ENV] = str(app_paths.app_dir())
    return env


def export_recorded(source: Path, outdir: Path, plan, source_digest: str, *,
                    compare_textures: bool = False) -> dict:
    """CLI 和 GUI 共用。写出过程中没有有效记录，全部成功才原子发布。"""
    target = outdir / EXPORT_RECORD
    target.unlink(missing_ok=True)
    info = export_obj.export(source, outdir, plan, compare_textures=compare_textures)
    if source_digest != file_digest(source):
        raise ValueError("导出期间 PMX 已被修改，请重新导出。")
    data = {"version": 1, "origin": _origin(source), "source": source_digest,
            "settings": {k: getattr(plan, k) for k in EXPORT_SETTINGS},
            "inputs": _inputs_digest(outdir, source.stem)}
    temp = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=outdir,
                                         prefix=".mmd2max-", delete=False) as stream:
            temp = Path(stream.name)
            json.dump(data, stream, allow_nan=False, sort_keys=True)
        temp.replace(target)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)
    return info


def export_problem(source: Path, outdir: Path, params: dict) -> str:
    """只检查装配实际消费的导出项。截图、物理开关等可在导出后切换。"""
    record = _record(outdir)
    if record.get("version") != 1:
        return "没有完整的导出记录"
    if record.get("origin") != _origin(source) or record.get("source") != file_digest(source):
        return "模型路径或 PMX 内容已改变"
    if record.get("settings") != params:
        return "当前参数与上次导出不一致"
    if record.get("inputs") != _inputs_digest(outdir, source.stem):
        return "导出文件已改变"
    return ""


def find_model(folder: Path) -> Path:
    if folder.is_file():
        return folder
    if not folder.is_dir():
        raise SystemExit(f"找不到模型或目录：{folder}")
    models = sorted({p.resolve() for p in folder.iterdir()
                     if p.is_file() and p.suffix.casefold() == ".pmx"})
    if not models:
        if any(p.suffix.casefold() == ".pmd" for p in folder.iterdir() if p.is_file()):
            raise SystemExit("目录内只有 PMD 模型。请先另存为 PMX 2.0 或 2.1。")
        raise SystemExit(f"目录里没有找到 .pmx：{folder}")
    if len(models) > 1:
        listing = "\n".join(f"  - {p.name}" for p in models)
        raise SystemExit(f"目录里有多个模型，请直接把要跑的那个文件传进来：\n{listing}")
    return models[0]


def summarize(pmx: Path, outdir: Path, model=None) -> None:
    if model is None:
        model = load_pmx(pmx)
    mapping, missing, conflicts = semantic.biped_targets(model)
    fingers, finger_links = semantic.finger_layout(mapping)
    spine_links = semantic.spine_link_count(mapping)

    def count(pred) -> int:
        # 必须同时看译名：很多模型的日文名是无意义代号（wt_0_0），
        # 真正的「Skirt_0_0 / hair_01」写在 name_en 里。只查 name 会谎报 0 根
        # （香菱-海灯节实测：日文名 0 命中，name + name_en 命中 432 根）。
        return sum(1 for b in model.bones if pred(f"{b.name} {b.name_en}"))

    hair = count(lambda n: any(k in n.lower() for k in ("hair", "髪", "毛")))
    skirt = count(lambda n: "裙" in n or "skirt" in n.lower())
    tex = [t for t in model.textures if t]

    print("\n=== 模型体检 ===")
    print(f"  文件        : {pmx.name}（{pmx.stat().st_size / 1024 / 1024:.1f} MB）")
    print(f"  顶点/面     : {len(model.vertices)} / {len(model.faces)}")
    print(f"  骨骼        : {len(model.bones)} 根（映射到 Biped {len(mapping)} 根）")
    print(f"  手指        : {fingers} 指 × {finger_links} 节")
    print(f"  脊柱        : {spine_links} 节（Pelvis 之上）")
    print(f"  材质/贴图   : {len(model.materials)} / {len(tex)}")
    print(f"  附属骨      : 裙 {skirt} 根，头发类 {hair} 根")
    print(f"  刚体/关节   : {len(model.rigid_bodies)} / {len(model.joints)}")
    print(f"  表情        : {len(model.morphs)}")
    if missing:
        print(f"  [!] 缺少必需人形骨: {'、'.join(missing)}")
    if conflicts:
        print(f"  [!] 语义冲突: {'、'.join(conflicts)}")
    print(f"\n  导出目录    : {outdir}")
    print(f"  Max 脚本    : {outdir / 'mmd2max_run.ms'}")


def main(argv: list[str]) -> int:
    # 第一句 print 之前把输出定成 UTF-8：不给编码时这里的 stdout 跟本地代码页（这台机
    # cp936），而打印的文本里有 GBK 编不出来的字符（⇒ 这类，见 mmd2max/console.py 文件头）。
    console.adopt_utf8_console()
    parser = argparse.ArgumentParser(prog=argv[0], allow_abbrev=False,
                                     description="PMX 转 OBJ 并生成 3ds Max 装配脚本")
    parser.add_argument("model", type=Path, help="PMX 文件或只包含一个 PMX 的目录")
    parser.add_argument("--height", type=float, default=160.0, help="目标身高（厘米）")
    parser.add_argument("--min-weight", type=float, default=0.0, help="参与蒙皮的最小总权重")
    parser.add_argument("--clavicle-trim", type=float, default=0.0, help="锁骨靠中线的裁剪宽度（厘米）")
    parser.add_argument("--drop-guides", action="store_true", help="移除无用途的辅助骨")
    parser.add_argument("--no-skin-enhance", action="store_true", help="关闭额外的蒙皮增强")
    parser.add_argument("--compare-textures", action="store_true", help="逐像素对比候选重复 PNG，最多两对")
    parser.add_argument("--physics", action="store_true", help="同时生成物理代理")
    parser.add_argument("--overwrite", action="store_true", help="允许覆盖其他目录的同名模型导出")
    options = parser.parse_args(argv[1:])
    height, min_weight, clavicle_trim = options.height, options.min_weight, options.clavicle_trim
    if not math.isfinite(height) or height <= 0:
        parser.error("--height 必须是正的有限数")
    if any(not math.isfinite(n) or n < 0 for n in (min_weight, clavicle_trim)):
        parser.error("--min-weight 和 --clavicle-trim 必须是非负有限数")
    drop_guides, physics = options.drop_guides, options.physics
    try:
        pmx = find_model(options.model.resolve())
        outdir = app_paths.test_runs_dir() / pmx.stem
        if not options.overwrite and different_source(pmx, outdir):
            raise ValueError(f"{outdir} 已有其他位置的同名模型导出。请另设 MMD2MAX_APP_DIR，"
                             "确认要替换时加 --overwrite。")
        return _convert(pmx, height, min_weight, clavicle_trim, drop_guides,
                        physics, not options.no_skin_enhance, options.compare_textures)
    except (PMXError, ValueError, OSError) as exc:
        print(f"转换失败：{exc}", file=sys.stderr)
        return 1


def _convert(pmx, height, min_weight, clavicle_trim, drop_guides, physics, enhance_skin, compare_textures=False):
    source_digest = file_digest(pmx)
    model = load_pmx(pmx)
    outdir = app_paths.test_runs_dir() / pmx.stem
    # 目录交给 export() 自己建：在这里先 mkdir 会在 auto_scale/export 抛错时
    # 留下一堆空目录，看起来像「跑过了」。
    scale = export_obj.auto_scale(pmx, target_cm=height, model=model)
    print(f"[1/3] 导出：{pmx.name}  scale={scale}（目标身高 {height}cm）"
          + ("　[--drop-guides] 辅助骨骼不导出" if drop_guides else ""))
    plan = export_obj.build_plan(pmx, scale=scale, min_weight=min_weight,
                                 keep_guides=not drop_guides,
                                 clavicle_trim_cm=clavicle_trim,
                                 enhance_skin=enhance_skin, model=model)
    info = export_recorded(pmx, outdir, plan, source_digest, compare_textures=compare_textures)
    print(f"      顶点 {info['vertex_count']}  面 {info['face_count']}  "
          f"骨骼 {info['bone_count']} -> {info['kept_bone_count']}")

    print("[2/3] 生成 Max 装配脚本（gen-only，不会启动 Max）")
    cmd = app_paths.obj_run_command(outdir, pmx.stem, "--shot", "--gen-only",
                                   *(["--physics"] if physics else []))
    # 不 capture 子进程输出：obj_run 打的是 UTF-8 中文，而 subprocess 在 Windows 上
    # 按本地代码页(GBK)解码管道，真实踩过 UnicodeDecodeError → result.stdout 变 None
    # → write() 抛 TypeError。让子进程直接继承 stdio 既正确又能实时看到进度。
    if subprocess.call(cmd, cwd=app_paths.app_dir(), env=child_env()) != 0:
        return 1

    print("[3/3] 体检")
    summarize(pmx, outdir, model=model)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
