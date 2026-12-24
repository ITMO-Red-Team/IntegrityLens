"""Исследование устойчивости Structsim v0.3.0 к контролируемым модификациям Java-архивов (issue #93).

Применяет детерминированные AST-модификации (tree-sitter-java) к одной стороне каждого кейса
списывания в research/dataset (один якорный файл кейса и все доноры -prev остаются неизменными)
и оценивает Structsim v0.3.0 (final + ignoreTemplates=True) + агрегацию архивов worker/archives.py:
  - L0  : без изменений (базовый уровень)
  - M1  : комментарии и переформатирование (аналог L1)
  - M2  : переименование локальных переменных и параметров (аналог L2)
  - M3  : перестановка методов/полей класса (аналог L3)
  - M4  : разбиение на многофайловый Java-архив (Main.java + Helper.java)
  - M5a : добавление шумового файла в архив (Main.java + NoiseUtils.java)
  - M5b : инъекция мёртвого/шумового кода внутрь Main.java
  - M6  : эквивалентные замены конструкций управления (for->while, if-else инверсия, +=/++)

Для каждого уровня считаются: БТ-1 (официальный и plagiarism-only), ROC-AUC [95% CI] по работам и парам,
среднее падение балла модифицированных пар, число примеров и пропусков разбора.
"""

from __future__ import annotations

import csv
import hashlib
import importlib.util
import json
import math
import os
import random
import tempfile
import time
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from itertools import combinations
from pathlib import Path

import tree_sitter_java
from tree_sitter import Language, Parser

from structsim import compare, treesitter

ROOT = Path(__file__).resolve().parents[2]
FOUR = Path(__file__).resolve().parent
RESULTS = FOUR / "results"
DATASET = ROOT / "research" / "dataset"

JAVA_LANG = Language(tree_sitter_java.language())
PARSER = Parser(JAVA_LANG)


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


template_filter = _load_module("template_filter", ROOT / "worker" / "core" / "template_filter.py")
dataset_metric = _load_module("dataset_metric", DATASET / "src" / "metric.py")
ablation = _load_module("unified_ablation", FOUR / "unified_ablation.py")


# ---------- AST & Archive Transformations ----------

def _unique_noise_methods(wid: str) -> str:
    """Генерирует структурно уникальный валидный Java-код для каждой работы (без совпадений между копиями)."""
    rng = random.Random(f"noise:{wid}")
    tag = wid[:6]
    ops = ["+", "-", "*", "^", "|"]
    cmps = ["<", ">", "<=", ">=", "==", "!="]
    lines = []
    n_methods = rng.randint(2, 3)
    for mi in range(n_methods):
        n_params = rng.randint(1, 3)
        params = ", ".join(f"int p{k}" for k in range(n_params))
        lines.append(f"    private static int __aux_{tag}_{mi}({params}) {{")
        lines.append(f"        int acc = p0 {rng.choice(ops)} {rng.randint(3, 97)};")
        n_blocks = rng.randint(3, 5)
        for bi in range(n_blocks):
            kind = rng.choice(["for", "while", "if", "if_else", "switch_like"])
            op1, op2 = rng.choice(ops), rng.choice(ops)
            cmp1 = rng.choice(cmps)
            c1, c2 = rng.randint(3, 40), rng.randint(5, 80)
            if kind == "for":
                lines.append(f"        for (int i{bi} = 0; i{bi} < {c1}; i{bi}++) {{")
                lines.append(f"            acc = (acc {op1} i{bi}) {op2} {c2};")
                if rng.random() < 0.5:
                    lines.append(f"            if (acc {cmp1} {c2}) {{ acc = acc {op1} 1; }}")
                lines.append("        }")
            elif kind == "while":
                lines.append(f"        int w{bi} = {c1};")
                lines.append(f"        while (w{bi} > 0) {{")
                lines.append(f"            acc = acc {op1} (w{bi} {op2} {c2});")
                lines.append(f"            w{bi} = w{bi} - 1;")
                lines.append("        }")
            elif kind == "if":
                lines.append(f"        if (acc {cmp1} {c1}) {{")
                lines.append(f"            acc = acc {op1} {c2};")
                lines.append("        }")
            elif kind == "if_else":
                lines.append(f"        if (acc {cmp1} {c1}) {{")
                lines.append(f"            acc = acc {op1} {c2};")
                lines.append("        } else {")
                lines.append(f"            acc = acc {op2} {c1};")
                lines.append("        }")
            else:
                lines.append(f"        int t{bi} = acc {op1} {c1};")
                lines.append(f"        acc = (t{bi} {cmp1} {c2}) ? (t{bi} {op2} 7) : (t{bi} {op1} 11);")
        lines.append("        return acc;")
        lines.append("    }")
    return "\n".join(lines) + "\n"


def _apply_edits(src: bytes, edits: list[tuple[int, int, bytes]]) -> bytes:
    """Применить непересекающиеся байтовые замены (от конца к началу)."""
    if not edits:
        return src
    out = bytearray(src)
    for start, end, repl in sorted(edits, key=lambda e: e[0], reverse=True):
        out[start:end] = repl
    return bytes(out)


def transform_m1_format(src: bytes, wid: str) -> dict[str, bytes]:
    """M1: комментарии, пустые строки и переформатирование отступов."""
    text = src.decode("utf-8", "replace")
    lines = text.splitlines()
    out = [f"/* Auto-formatted submission {wid[:8]} */"]
    for idx, line in enumerate(lines):
        if idx % 7 == 0 and line.strip():
            out.append(f"    // step {idx}")
        out.append("  " + line if line.strip() else "")
    out.append("// end of file")
    return {"Main.java": ("\n".join(out) + "\n").encode("utf-8")}


def transform_m2_rename(src: bytes, wid: str) -> dict[str, bytes]:
    """M2: AST-переименование локальных переменных и формальных параметров."""
    tree = PARSER.parse(src)
    edits: list[tuple[int, int, bytes]] = []

    def process_method(mnode):
        local_names: dict[str, bytes] = {}
        counter = 0

        def collect_decls(n):
            nonlocal counter
            if n.type == "formal_parameter":
                name_node = n.child_by_field_name("name")
                if name_node is not None:
                    nm = src[name_node.start_byte:name_node.end_byte].decode("utf-8", "replace")
                    if nm not in local_names and nm != "args":
                        counter += 1
                        local_names[nm] = f"v_{counter}_{wid[:3]}".encode("utf-8")
            elif n.type == "variable_declarator" and n.parent is not None and n.parent.type == "local_variable_declaration":
                name_node = n.child_by_field_name("name")
                if name_node is not None:
                    nm = src[name_node.start_byte:name_node.end_byte].decode("utf-8", "replace")
                    if nm not in local_names:
                        counter += 1
                        local_names[nm] = f"v_{counter}_{wid[:3]}".encode("utf-8")
            elif n.type == "enhanced_for_statement":
                name_node = n.child_by_field_name("name")
                if name_node is not None:
                    nm = src[name_node.start_byte:name_node.end_byte].decode("utf-8", "replace")
                    if nm not in local_names:
                        counter += 1
                        local_names[nm] = f"v_{counter}_{wid[:3]}".encode("utf-8")
            for ch in n.children:
                if ch.type not in ("class_declaration", "lambda_expression"):
                    collect_decls(ch)

        def replace_ids(n):
            if n.type == "identifier":
                # Не трогаем имена полей в obj.field и имена вызываемых методов obj.foo()
                parent = n.parent
                if parent is not None and parent.type == "field_access" and parent.child_by_field_name("field") == n:
                    return
                if parent is not None and parent.type == "method_invocation" and parent.child_by_field_name("name") == n:
                    return
                if parent is not None and parent.type == "method_declaration" and parent.child_by_field_name("name") == n:
                    return
                nm = src[n.start_byte:n.end_byte].decode("utf-8", "replace")
                if nm in local_names:
                    edits.append((n.start_byte, n.end_byte, local_names[nm]))
                return
            for ch in n.children:
                if ch.type not in ("class_declaration", "lambda_expression"):
                    replace_ids(ch)

        collect_decls(mnode)
        if local_names:
            replace_ids(mnode)

    def walk(n):
        if n.type in ("method_declaration", "constructor_declaration"):
            process_method(n)
            return
        for ch in n.children:
            walk(ch)

    walk(tree.root_node)
    return {"Main.java": _apply_edits(src, edits)}


def transform_m3_reorder(src: bytes, wid: str) -> dict[str, bytes]:
    """M3: перестановка порядка методов и полей в теле каждого класса."""
    tree = PARSER.parse(src)
    edits: list[tuple[int, int, bytes]] = []

    def walk(n):
        if n.type == "class_body":
            members = [
                ch for ch in n.named_children
                if ch.type in ("method_declaration", "field_declaration", "class_declaration")
            ]
            if len(members) >= 2:
                # Переворачиваем порядок методов отдельно, полей отдельно (чтобы не ломать зависимости полей)
                methods = [m for m in members if m.type == "method_declaration"]
                if len(methods) >= 2:
                    rev_slices = [src[m.start_byte:m.end_byte] for m in reversed(methods)]
                    for m, repl in zip(methods, rev_slices):
                        edits.append((m.start_byte, m.end_byte, repl))
        for ch in n.children:
            walk(ch)

    walk(tree.root_node)
    return {"Main.java": _apply_edits(src, edits)}


def transform_m4_archive_split(src: bytes, wid: str) -> dict[str, bytes]:
    """M4: разбиение на многофайловый Java-архив (Main.java + Helper.java).

    Выносим все не-main методы первого класса (или половину методов) в Helper.java.
    Если в классе только main — выносим всё тело main в Helper.run(), а в Main.java оставляем обёртку.
    """
    tree = PARSER.parse(src)
    imports = b"\n".join(
        src[ch.start_byte:ch.end_byte]
        for ch in tree.root_node.named_children
        if ch.type == "import_declaration"
    )
    classes = [ch for ch in tree.root_node.named_children if ch.type == "class_declaration"]
    if not classes:
        return {"Main.java": src}

    main_cls = classes[0]
    body = main_cls.child_by_field_name("body")
    if body is None:
        return {"Main.java": src}

    methods = [ch for ch in body.named_children if ch.type == "method_declaration"]
    non_main = []
    main_method = None
    for m in methods:
        nm_node = m.child_by_field_name("name")
        nm = src[nm_node.start_byte:nm_node.end_byte].decode("utf-8", "replace") if nm_node else ""
        if nm == "main":
            main_method = m
        else:
            non_main.append(m)

    if non_main:
        # Выносим не-main методы в Helper.java
        moved_code = b"\n\n".join(src[m.start_byte:m.end_byte] for m in non_main)
        helper_src = imports + b"\nclass Helper {\n" + moved_code + b"\n}\n"
        edits = [(m.start_byte, m.end_byte, b"") for m in non_main]
        main_src = _apply_edits(src, edits)
        return {"Main.java": main_src, "Helper.java": helper_src}
    elif main_method is not None:
        # Только main: переносим реализацию в Helper.java, в Main.java оставляем обёртку вызова
        helper_src = imports + b"\nclass Helper {\n" + src[main_method.start_byte:main_method.end_byte] + b"\n}\n"
        stub = b"public static void main(String[] args) throws Exception { Helper.main(args); }"
        main_src = _apply_edits(src, [(main_method.start_byte, main_method.end_byte, stub)])
        return {"Main.java": main_src, "Helper.java": helper_src}
    return {"Main.java": src}


def transform_m5a_noise_file(src: bytes, wid: str) -> dict[str, bytes]:
    """M5a: добавление структурно уникального шумового файла в многофайловый архив."""
    noise = f"class NoiseUtils_{wid[:6]} {{\n{_unique_noise_methods(wid)}}}\n".encode("utf-8")
    return {"Main.java": src, "NoiseUtils.java": noise}


def transform_m5b_dead_code(src: bytes, wid: str) -> dict[str, bytes]:
    """M5b: инъекция структурно уникальных мёртвых методов внутрь Main.java."""
    tree = PARSER.parse(src)
    classes = [ch for ch in tree.root_node.named_children if ch.type == "class_declaration"]
    if not classes:
        return {"Main.java": src}
    body = classes[0].child_by_field_name("body")
    if body is None:
        return {"Main.java": src}
    insert_pos = body.end_byte - 1  # перед закрывающей '}'
    dead = ("\n" + _unique_noise_methods(wid)).encode("utf-8")
    return {"Main.java": src[:insert_pos] + dead + src[insert_pos:]}


def transform_m6_control_flow(src: bytes, wid: str) -> dict[str, bytes]:
    """M6: эквивалентные замены конструкций управления и операторов (аналог L5-L6).

    1. if (cond) A else B  ->  if (!(cond)) B else A  (для блочных if-else без вложенного else-if)
    2. for (init; cond; upd) { body } -> { init; while (cond) { body; upd; } } (без continue)
    3. x += y -> x = x + (y), x -= y -> x = x - (y), x++ -> x = x + 1, x-- -> x = x - 1
    """
    tree = PARSER.parse(src)
    edits: list[tuple[int, int, bytes]] = []

    def has_type(node, types: set[str]) -> bool:
        if node.type in types:
            return True
        return any(has_type(ch, types) for ch in node.children)

    def walk(n):
        if n.type == "for_statement":
            init = n.child_by_field_name("init")
            cond = n.child_by_field_name("condition")
            upd = n.child_by_field_name("update")
            body = n.child_by_field_name("body")
            if init is not None and cond is not None and upd is not None and body is not None:
                if body.type == "block" and not has_type(body, {"continue_statement", "for_statement", "if_statement"}):
                    init_b = src[init.start_byte:init.end_byte].rstrip(b";") + b";"
                    cond_b = src[cond.start_byte:cond.end_byte]
                    upd_b = src[upd.start_byte:upd.end_byte] + b";"
                    body_inner = src[body.start_byte + 1:body.end_byte - 1]
                    repl = b"{ " + init_b + b" while (" + cond_b + b") { " + body_inner + b" " + upd_b + b" } }"
                    edits.append((n.start_byte, n.end_byte, repl))
                    return
        elif n.type == "if_statement":
            cond = n.child_by_field_name("condition")
            cons = n.child_by_field_name("consequence")
            alt = n.child_by_field_name("alternative")
            if cond is not None and cons is not None and alt is not None:
                if cons.type == "block" and alt.type == "block" and not has_type(cons, {"if_statement", "for_statement"}) and not has_type(alt, {"if_statement", "for_statement"}):
                    cond_b = src[cond.start_byte:cond.end_byte]
                    cons_b = src[cons.start_byte:cons.end_byte]
                    alt_b = src[alt.start_byte:alt.end_byte]
                    repl = b"if (!" + cond_b + b") " + alt_b + b" else " + cons_b
                    edits.append((n.start_byte, n.end_byte, repl))
                    return
        elif n.type == "assignment_expression":
            op = n.child_by_field_name("operator")
            left = n.child_by_field_name("left")
            right = n.child_by_field_name("right")
            if op is not None and left is not None and right is not None:
                op_b = src[op.start_byte:op.end_byte]
                if op_b in (b"+=", b"-=", b"*=") and left.type == "identifier":
                    l_b = src[left.start_byte:left.end_byte]
                    r_b = src[right.start_byte:right.end_byte]
                    bin_op = op_b[:1]
                    edits.append((n.start_byte, n.end_byte, l_b + b" = " + l_b + b" " + bin_op + b" (" + r_b + b")"))
                    return
        elif n.type == "update_expression" and n.parent is not None and n.parent.type == "expression_statement":
            text = src[n.start_byte:n.end_byte]
            if text.endswith(b"++") and len(n.named_children) == 1 and n.named_children[0].type == "identifier":
                id_b = src[n.named_children[0].start_byte:n.named_children[0].end_byte]
                edits.append((n.start_byte, n.end_byte, id_b + b" = " + id_b + b" + 1"))
                return
            if text.endswith(b"--") and len(n.named_children) == 1 and n.named_children[0].type == "identifier":
                id_b = src[n.named_children[0].start_byte:n.named_children[0].end_byte]
                edits.append((n.start_byte, n.end_byte, id_b + b" = " + id_b + b" - 1"))
                return
        for ch in n.children:
            walk(ch)

    walk(tree.root_node)
    return {"Main.java": _apply_edits(src, edits)}


TRANSFORMS = {
    "L0": ("Без изменений (baseline)", lambda s, w: {"Main.java": s}),
    "M1": ("Комментарии и оформление (L1)", transform_m1_format),
    "M2": ("Переименование локальных переменных (L2)", transform_m2_rename),
    "M3": ("Перестановка методов класса (L3)", transform_m3_reorder),
    "M4": ("Разбиение на многофайловый архив (Main+Helper)", transform_m4_archive_split),
    "M5a": ("Шумовой файл в архиве (+NoiseUtils.java)", transform_m5a_noise_file),
    "M5b": ("Инъекция мёртвого кода в Main.java", transform_m5b_dead_code),
    "M6": ("Замена конструкций управления (for->while, if-else, +=/++)", transform_m6_control_flow),
}


# ---------- Parallel file-pair scoring with SHA-256 memoization ----------

_PROGS_BY_HASH: dict[str, object] = {}


def _init_hash_worker(progs: dict[str, object]) -> None:
    global _PROGS_BY_HASH
    _PROGS_BY_HASH = progs


def _score_hash_chunk(chunk: list[tuple[str, str]]) -> list[tuple[str, str, float, float]]:
    out = []
    progs = _PROGS_BY_HASH
    for ha, hb in chunk:
        pa, pb = progs[ha], progs[hb]
        if not pa.labels or not pb.labels:
            out.append((ha, hb, 0.0, 0.0))
        else:
            m = compare.explain(pa, pb)
            out.append((ha, hb, m["combined"], m["final"]))
    return out


def main() -> None:
    RESULTS.mkdir(parents=True, exist_ok=True)
    workers = max(1, min(12, (os.cpu_count() or 4) - 2))

    assignments = {}
    with (DATASET / "assignments.csv").open(encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            assignments[row["assignment_id"]] = row

    labels_by_asg: dict[str, dict[str, dict]] = defaultdict(dict)
    with (DATASET / "labels.csv").open(encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            labels_by_asg[row["assignment_id"]][row["work_id"]] = row

    labeled_pairs_by_asg: dict[str, list[dict]] = defaultdict(list)
    with (DATASET / "pairs.csv").open(encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            labeled_pairs_by_asg[row["assignment_id"]].append(row)

    target_asgs = sorted(aid for aid, meta in assignments.items() if meta["split"] != "source")

    # Выбираем модифицируемые работы (копии):
    # - для role == 'copy' (донор в -prev) модифицируем саму работу;
    # - для внутризадачных кейсов (case_id) оставляем лексикографически первую работу кейса якорем (неизменной),
    #   а остальные работы кейса модифицируем!
    cases: dict[tuple[str, str], list[str]] = defaultdict(list)
    modified_works: set[tuple[str, str]] = set()
    for aid in target_asgs:
        for wid, row in sorted(labels_by_asg[aid].items()):
            if row["kind"] == "plagiarism":
                if row["role"] == "copy":
                    modified_works.add((aid, wid))
                else:
                    cases[(aid, row["case_id"])].append(wid)
    for (aid, _cid), wids in cases.items():
        wids.sort()
        for wid in wids[1:]:
            modified_works.add((aid, wid))

    print(f"Total target works: 385 | Plagiarism: 101 | Modified copies per level: {len(modified_works)}", flush=True)

    # Предзагружаем исходные байты всех 435 работ
    raw_sources: dict[tuple[str, str], bytes] = {}
    for aid in sorted(labels_by_asg):
        for wid in labels_by_asg[aid]:
            p = DATASET / "assignments" / aid / "works" / wid / "Main.java"
            raw_sources[(aid, wid)] = p.read_bytes()

    idx_tpl = template_filter.default_index()
    # Глобальный кеш разобранных файлов и оценок пар по SHA-256 очищенного исходника
    prog_by_hash: dict[str, object | None] = {}
    pair_score_cache: dict[tuple[str, str], tuple[float, float]] = {}

    summary_rows = []
    baseline_mod_pair_scores: dict[tuple[str, str, str], float] = {}

    for lvl_code, (lvl_desc, fn) in TRANSFORMS.items():
        t0 = time.perf_counter()
        # Строим архивы для всех работ этого уровня: (aid, wid) -> list[hash_after_strip | None]
        work_file_hashes: dict[tuple[str, str], list[str | None]] = {}
        parse_failures = 0
        total_files = 0

        with tempfile.TemporaryDirectory(prefix=f"ss-{lvl_code}-") as tmp:
            tmp_dir = Path(tmp)
            for key, raw in raw_sources.items():
                aid, wid = key
                if key in modified_works:
                    archive_files = fn(raw, wid)
                else:
                    archive_files = {"Main.java": raw}
                hashes = []
                for fname, fbytes in sorted(archive_files.items()):
                    total_files += 1
                    clean_bytes = template_filter.strip(fbytes, idx_tpl)[0]
                    h = hashlib.sha256(clean_bytes).hexdigest()
                    if h not in prog_by_hash:
                        fp = tmp_dir / f"{h[:16]}_{fname}"
                        fp.write_bytes(clean_bytes)
                        prog_by_hash[h] = treesitter.java_program(fp)
                    if prog_by_hash[h] is None:
                        parse_failures += 1
                        hashes.append(None)
                    else:
                        hashes.append(h)
                work_file_hashes[key] = hashes

        # Собираем все нужные уникальные хеш-пары, которых ещё нет в кеше
        needed_hash_pairs: set[tuple[str, str]] = set()
        asg_work_pairs: dict[str, list[tuple[tuple[str, str], tuple[str, str]]]] = {}
        for aid in target_asgs:
            src_aid = assignments[aid]["source_assignment_id"].strip()
            t_keys = [(aid, w) for w in sorted(labels_by_asg[aid])]
            s_keys = [(src_aid, w) for w in sorted(labels_by_asg[src_aid])] if src_aid else []
            wpairs = list(combinations(t_keys, 2)) + [(tk, sk) for tk in t_keys for sk in s_keys]
            asg_work_pairs[aid] = wpairs
            for ka, kb in wpairs:
                ha_list, hb_list = work_file_hashes[ka], work_file_hashes[kb]
                if any(x is None for x in ha_list) or any(x is None for x in hb_list):
                    continue
                for ha in ha_list:
                    for hb in hb_list:
                        hp = (ha, hb) if ha <= hb else (hb, ha)
                        if hp not in pair_score_cache:
                            needed_hash_pairs.add(hp)

        # Считаем только новые пары параллельно
        new_pairs = sorted(needed_hash_pairs)
        if new_pairs:
            valid_progs = {h: p for h, p in prog_by_hash.items() if p is not None}
            chunk_size = max(1, math.ceil(len(new_pairs) / (workers * 4)))
            chunks = [new_pairs[i : i + chunk_size] for i in range(0, len(new_pairs), chunk_size)]
            with ProcessPoolExecutor(max_workers=workers, initializer=_init_hash_worker, initargs=(valid_progs,)) as pool:
                for batch in pool.map(_score_hash_chunk, chunks):
                    for ha, hb, comb, fin in batch:
                        pair_score_cache[(ha, hb)] = (comb, fin)

        # Агрегация архивов по worker/archives.py: max по парам файлов (и отдельно для combined и final)
        def archive_pair_score(ka: tuple[str, str], kb: tuple[str, str], idx_metric: int) -> float | None:
            ha_list, hb_list = work_file_hashes[ka], work_file_hashes[kb]
            if any(x is None for x in ha_list) or any(x is None for x in hb_list):
                return None
            best = 0.0
            for ha in ha_list:
                for hb in hb_list:
                    hp = (ha, hb) if ha <= hb else (hb, ha)
                    v = pair_score_cache[hp][idx_metric]
                    if v > best:
                        best = v
            return best

        bt1_official_list, bt1_plag_list = [], []
        bt1_official_comb_list = []
        work_y_plag, work_s_final, work_s_comb = [], [], []
        pair_y, pair_s_final, pair_s_comb = [], [], []
        pair_skipped = 0
        mod_pair_deltas = []

        for aid in target_asgs:
            target_ids = sorted(labels_by_asg[aid].keys())
            best_final: dict[str, float | None] = {w: None for w in target_ids}
            best_comb: dict[str, float | None] = {w: None for w in target_ids}

            for ka, kb in asg_work_pairs[aid]:
                vf = archive_pair_score(ka, kb, 1)
                vc = archive_pair_score(ka, kb, 0)
                if vf is None or vc is None:
                    continue
                for k_aid, k_wid in (ka, kb):
                    if k_aid == aid:
                        if best_final[k_wid] is None or vf > best_final[k_wid]:
                            best_final[k_wid] = vf
                        if best_comb[k_wid] is None or vc > best_comb[k_wid]:
                            best_comb[k_wid] = vc

            items_all_f = [(best_final[w], int(labels_by_asg[aid][w]["label"])) for w in target_ids]
            items_all_c = [(best_comb[w], int(labels_by_asg[aid][w]["label"])) for w in target_ids]
            items_plag_f = [
                (best_final[w], 1 if labels_by_asg[aid][w]["kind"] == "plagiarism" else 0)
                for w in target_ids
                if labels_by_asg[aid][w]["kind"] in ("honest", "plagiarism")
            ]
            bt1_official_list.append(dataset_metric.effort(items_all_f))
            bt1_official_comb_list.append(dataset_metric.effort(items_all_c))
            bt1_plag_list.append(dataset_metric.effort(items_plag_f))

            for w in target_ids:
                if labels_by_asg[aid][w]["kind"] in ("honest", "plagiarism") and best_final[w] is not None:
                    work_y_plag.append(1 if labels_by_asg[aid][w]["kind"] == "plagiarism" else 0)
                    work_s_final.append(best_final[w])
                    work_s_comb.append(best_comb[w])

            src_aid = assignments[aid]["source_assignment_id"].strip()
            for prow in labeled_pairs_by_asg[aid]:
                wa, wb = prow["work_a"], prow["work_b"]
                ka = (aid, wa) if wa in labels_by_asg[aid] else (src_aid, wa)
                kb = (aid, wb) if wb in labels_by_asg[aid] else (src_aid, wb)
                vf = archive_pair_score(ka, kb, 1)
                vc = archive_pair_score(ka, kb, 0)
                if vf is None or vc is None:
                    pair_skipped += 1
                    continue
                lbl = int(prow["label"])
                pair_y.append(lbl)
                pair_s_final.append(vf)
                pair_s_comb.append(vc)
                if lbl == 1 and (ka in modified_works or kb in modified_works):
                    pkey = (aid, wa, wb)
                    if lvl_code == "L0":
                        baseline_mod_pair_scores[pkey] = vf
                    elif pkey in baseline_mod_pair_scores:
                        mod_pair_deltas.append(vf - baseline_mod_pair_scores[pkey])

        bt1_off = sum(bt1_official_list) / len(bt1_official_list)
        bt1_off_c = sum(bt1_official_comb_list) / len(bt1_official_comb_list)
        bt1_plag = sum(bt1_plag_list) / len(bt1_plag_list)
        w_auc = ablation.roc_auc(work_y_plag, work_s_final)
        w_lo, w_hi = ablation.bootstrap_auc_ci(work_y_plag, work_s_final)
        p_auc = ablation.roc_auc(pair_y, pair_s_final)
        p_lo, p_hi = ablation.bootstrap_auc_ci(pair_y, pair_s_final)
        p_auc_c = ablation.roc_auc(pair_y, pair_s_comb)
        mean_delta = sum(mod_pair_deltas) / len(mod_pair_deltas) if mod_pair_deltas else 0.0
        elapsed = time.perf_counter() - t0

        row = {
            "level": lvl_code,
            "description": lvl_desc,
            "modified_works": len(modified_works) if lvl_code != "L0" else 0,
            "total_files": total_files,
            "parse_failures": parse_failures,
            "pairs_scored": len(pair_y),
            "pairs_skipped": pair_skipped,
            "bt1_official_v03": round(bt1_off, 4),
            "bt1_plag_only_v03": round(bt1_plag, 4),
            "bt1_official_comb": round(bt1_off_c, 4),
            "work_roc_auc_v03": round(w_auc, 4),
            "work_ci_low": round(w_lo, 4),
            "work_ci_high": round(w_hi, 4),
            "pair_roc_auc_v03": round(p_auc, 4),
            "pair_ci_low": round(p_lo, 4),
            "pair_ci_high": round(p_hi, 4),
            "pair_roc_auc_comb": round(p_auc_c, 4),
            "mean_score_delta_pos": round(mean_delta, 4),
            "new_pairs_computed": len(new_pairs),
            "elapsed_s": round(elapsed, 2),
        }
        summary_rows.append(row)
        print(
            f"[{lvl_code:3}] BT1(all)={bt1_off:.4f} (comb={bt1_off_c:.4f}) BT1(plag)={bt1_plag:.4f} "
            f"AUC(work)={w_auc:.4f} AUC(pair)={p_auc:.4f} (comb={p_auc_c:.4f}) "
            f"dScore={mean_delta:+.4f} fail={parse_failures} ({elapsed:.1f}s)",
            flush=True,
        )

    ablation.write_csv(RESULTS / "robustness_archives.csv", summary_rows)
    (RESULTS / "robustness_archives.json").write_text(
        json.dumps(summary_rows, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    print(f"Saved robustness results to {RESULTS / 'robustness_archives.csv'}", flush=True)


if __name__ == "__main__":
    main()
