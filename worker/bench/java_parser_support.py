"""Reproduce the Java syntax checks for IntegrityLens issue #76."""

import argparse
import json
import os
import subprocess
import sys
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory
from textwrap import dedent
from uuid import UUID

from structsim import treesitter

from worker import archives
from worker.core import structsim, v2


CASES = (
    ("8", "lambda-method-ref", """
        class Example {
            long count(java.util.List<String> values) {
                return values.stream().map(String::trim).filter(s -> !s.isEmpty()).count();
            }
        }
    """),
    ("9", "module-descriptor", "module example { requires java.logging; }"),
    ("9", "try-existing-resource", """
        class Example {
            void use(AutoCloseable resource) throws Exception { try (resource) { work(); } }
            void work() {}
        }
    """),
    ("10", "local-var", "class Example { int f() { var x = 1; return x + 2; } }"),
    ("11", "lambda-var", """
        class Example {
            java.util.function.IntUnaryOperator f() { return (var x) -> x + 1; }
        }
    """),
    ("14", "switch-yield", """
        class Example {
            int f(int x) { return switch (x) { case 1 -> 2; default -> { yield x + 3; } }; }
        }
    """),
    ("15", "text-block", '''
        class Example {
            String f() { return """
                alpha
                beta
                """; }
        }
    '''),
    ("16", "record-only", "record Example(int x, int y) {}"),
    ("16", "record-compact-constructor", """
        record Example(int x, int y) {
            Example { if (x < 0) throw new IllegalArgumentException(); }
            int sum() { return x + y; }
        }
    """),
    ("16", "instanceof-pattern", """
        class Example {
            int f(Object value) { return value instanceof String s ? s.length() : 0; }
        }
    """),
    ("17", "sealed-non-sealed", """
        sealed interface Example permits First, Second { int value(); }
        final class First implements Example { public int value() { return 1; } }
        non-sealed class Second implements Example { public int value() { return 2; } }
    """),
    ("21", "switch-type-null-guard", """
        class Example {
            int f(Object o) {
                return switch (o) {
                    case null -> -1;
                    case String s when !s.isEmpty() -> s.length();
                    case String s -> 0;
                    default -> 1;
                };
            }
        }
    """),
    ("21", "nested-record-pattern", """
        record Point(int x, int y) {}
        record Box(Point point) {}
        class Example {
            int f(Object o) {
                if (o instanceof Box(Point(int x, int y))) return x + y;
                return switch (o) {
                    case Box(Point(int x, int y)) when x > 0 -> x + y;
                    default -> 0;
                };
            }
        }
    """),
    ("21–22 preview", "string-template", r'''
        class Example { String f(String name) { return STR."Hello \{name}"; } }
    '''),
    ("22", "unnamed-local", "class Example { int f() { int _ = 1; return 2; } }"),
    ("22", "unnamed-record-pattern", """
        record Point(int x, int y) {}
        class Example {
            int f(Object o) {
                return switch (o) { case Point(int x, _) -> x; default -> 0; };
            }
        }
    """),
    ("25", "compact-source", "void main() { System.out.println(1 + 2); }"),
    ("25", "module-import", """
        import module java.base;
        class Example { int f() { return List.of(1, 2).size(); } }
    """),
    ("25", "flexible-constructor", """
        class Parent { Parent(int n) {} }
        class Example extends Parent {
            Example(int n) {
                if (n < 0) throw new IllegalArgumentException();
                super(n);
            }
        }
    """),
    ("23–26 preview", "primitive-pattern", """
        class Example {
            int f(long n) { return switch (n) { case int x -> x; default -> 0; }; }
        }
    """),
    ("control", "unicode-escaped-keyword", r"cl\u0061ss Example { int f() { return 42; } }"),
    ("control", "type-error", 'class Example { int f() { return "wrong type"; } }'),
    ("control", "missing-semicolon", "class Example { int f() { return 1 } }"),
    ("control", "unfinished-source", "class Example { int f( { return 1;"),
    ("control", "comment-only", "// no executable code"),
)

CONTROL = "class Control { int total(int n) { int s = 0; while (n > 0) { s += n--; } return s; } }"
REJECTED = {"module-import", "flexible-constructor", "unicode-escaped-keyword", "unfinished-source"}
NO_LABELS = {"record-only", "comment-only"}


def write_source(path, source):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(dedent(source).strip() + "\n", encoding="utf-8")


def run_worker(root, sources, target_ids, params):
    input_dir = root / "input"
    output_dir = root / "output"
    job = {
        "contract": v2.CONTRACT,
        "runId": str(UUID(int=1000)),
        "revision": 0,
        "method": "structsim",
        "methodVersion": v2.method_version(),
        "params": params,
        "submissions": [],
    }
    for submission_id, source in sources.items():
        filename = "source.java"
        write_source(input_dir / "submissions" / submission_id / filename, source)
        job["submissions"].append({
            "id": submission_id, "language": "java", "files": [filename],
            "scope": "target" if submission_id in target_ids else "source",
        })
    (input_dir / "job.json").write_text(json.dumps(job), encoding="utf-8")
    subprocess.run(
        [sys.executable, "-m", "worker.core.v2", "--input", str(input_dir), "--output", str(output_dir)],
        check=True, stdout=subprocess.DEVNULL,
    )
    result = json.loads((output_dir / "result.json").read_text(encoding="utf-8"))
    v2.validate_result(job, result)
    return result


def pair_status(pair):
    if pair["value"] is not None:
        return "ok"
    assert pair["details"] == {} and pair["fragments"] == []
    return pair["reason"]["code"]


def check_javac(sample, release, name):
    """Compare the parser with javac 21, without compiling student submissions."""
    if release.isdecimal() and int(release) <= 21:
        checks = [(release, True)]
        if release == "21":
            checks.append(("17", False))
    elif name == "string-template":
        checks = [("21", True)]
    elif release == "control":
        checks = [("17", name in {"unicode-escaped-keyword", "comment-only"})]
    else:
        return
    for level, expected in checks:
        preview = ["--enable-preview"] if name == "string-template" else []
        result = subprocess.run(
            ["javac", "-proc:none", "-source", level, *preview, "-d", str(sample.parent), str(sample)],
            capture_output=True, text=True,
        )
        assert result.returncode == (0 if expected else 1), (name, level, result.stderr)
        print(f"javac -source {level} {' '.join(preview)} {name}: {'ok' if expected else 'rejected'}")


def check_mixed(root):
    cases = {name: source for _, name, source in CASES}
    # Two failed files, one of them next to a valid source in the same archive.
    samples = [
        ("a", cases["missing-semicolon"]), ("b", CONTROL), ("b", cases["unfinished-source"]),
        ("c", cases["lambda-method-ref"]), ("c", cases["record-only"]), ("d", cases["unicode-escaped-keyword"]),
    ]
    sources, files = {}, {}
    for index, (owner, source) in enumerate(samples, start=1):
        fid = str(UUID(int=index))
        sources[fid] = source
        files[fid] = {"submission_id": owner, "scope": "target", "lines": len(source.strip().splitlines())}
    result = run_worker(root, sources, set(sources), {})
    statuses = [pair_status(pair) for pair in result["pairs"]]
    assert statuses.count("ok") == 6
    assert statuses.count("NOT_PARSED_A") == 2
    assert statuses.count("NOT_PARSED_B") == 6
    assert statuses.count("NOT_PARSED_BOTH") == 1
    print("\nFile pairs:", ", ".join(statuses))

    grouped = archives.similarity(result, files)
    assert grouped["errors"] == {"b": str(UUID(int=3)), "d": str(UUID(int=6))}
    by_archive = {(p["a"], p["b"]): pair_status(p) for p in grouped["pairs"]}
    assert by_archive == {
        ("a", "b"): "NOT_PARSED_B", ("a", "c"): "ok", ("a", "d"): "NOT_PARSED_B",
        ("b", "c"): "NOT_PARSED_A", ("b", "d"): "NOT_PARSED_BOTH", ("c", "d"): "NOT_PARSED_B",
    }, by_archive
    print("Archive pairs:", by_archive)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--javac", action="store_true", help="also check examples with JDK 21")
    args = parser.parse_args()
    if args.javac:
        print(subprocess.check_output(["javac", "-version"], text=True).strip())
    semgrep = os.environ.get("SEMGREP_CORE", "semgrep-core")
    print(subprocess.check_output([semgrep, "-version"], text=True).strip())
    print(f"tree-sitter {version('tree-sitter')}, tree-sitter-java {version('tree-sitter-java')}")
    print(v2.method_version())
    control_id = str(UUID(int=0))
    sources = {control_id: CONTROL}
    with TemporaryDirectory(prefix="structsim-java-") as temporary:
        root = Path(temporary)
        observations = {}
        for index, (release, name, source) in enumerate(CASES, start=1):
            submission_id = str(UUID(int=index))
            sources[submission_id] = source
            sample = root / "samples" / name / ("module-info.java" if name == "module-descriptor" else "source.java")
            write_source(sample, source)
            if args.javac:
                check_javac(sample, release, name)
            tree = treesitter._parser().parse(sample.read_bytes())
            program, reason = structsim._parse(sample)
            assert tree.root_node.has_error == (name in REJECTED or name == "missing-semicolon"), name
            assert (reason == structsim.NO_LABELS) == (name in NO_LABELS), name
            assert (program is None) == (name in REJECTED or name in NO_LABELS), name
            labels = len(program.labels) if program else (0 if reason == structsim.NO_LABELS else reason)
            observations[submission_id] = (release, name, "error" if tree.root_node.has_error else "ok", labels)

        raw = run_worker(root / "raw", sources, {control_id}, {"ignoreTemplates": False})
        actual = run_worker(root / "default", sources, {control_id}, {})
        assert raw["params"]["ignoreTemplates"] is False and actual["params"]["ignoreTemplates"] is True
        runs = [{p["b"]: p for p in result["pairs"]} for result in (raw, actual)]
        print("\nrelease\tcase\ttree-sitter\tlabels or reason\tworker raw\tworker default")
        for sid, observation in observations.items():
            name = observation[1]
            outcomes = []
            for run in runs:
                pair = run[sid]
                status = pair_status(pair)
                assert status == ("NOT_PARSED_B" if name in REJECTED else "ok"), (name, pair)
                if name in NO_LABELS:
                    assert pair["value"] == 0.0 and not pair["details"] and not pair["fragments"], (name, pair)
                    status = "0.0"
                outcomes.append(status)
            print(*observation, *outcomes, sep="\t")
        check_mixed(root / "mixed")


if __name__ == "__main__":
    main()
