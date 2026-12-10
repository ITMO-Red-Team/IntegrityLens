"""Reproduce the Java syntax checks for IntegrityLens issue #76."""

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


def main():
    semgrep = os.environ.get("SEMGREP_CORE", "semgrep-core")
    print(subprocess.check_output([semgrep, "-version"], text=True).strip())
    print(f"tree-sitter {version('tree-sitter')}, tree-sitter-java {version('tree-sitter-java')}")
    print(v2.method_version())
    control_id = str(UUID(int=0))
    sources = {control_id: CONTROL}
    with TemporaryDirectory(prefix="structsim-java-") as temporary:
        root = Path(temporary)
        observations = []
        for index, (release, name, source) in enumerate(CASES, start=1):
            submission_id = str(UUID(int=index))
            sources[submission_id] = source
            sample = root / "samples" / name / ("module-info.java" if name == "module-descriptor" else "source.java")
            write_source(sample, source)
            tree = treesitter._parser().parse(sample.read_bytes())
            program, reason = structsim._parse(sample)
            labels = str(len(program.labels)) if program is not None else reason
            observations.append((release, name, "error" if tree.root_node.has_error else "ok", labels))

        raw = run_worker(root / "raw", sources, {control_id}, {"ignoreTemplates": False})
        actual = run_worker(root / "default", sources, {control_id}, {})
        assert actual["params"]["ignoreTemplates"] is True
        print("\nrelease\tcase\ttree-sitter\tlabels or reason\tworker raw\tworker default")
        for observation, first, second in zip(observations, raw["pairs"], actual["pairs"], strict=True):
            assert first["a"] == second["a"] == control_id and first["b"] == second["b"]
            print(*observation, pair_status(first), pair_status(second), sep="\t")

        case_sources = {name: source for _, name, source in CASES}
        pair_sources = {
            str(UUID(int=index)): source for index, source in enumerate((
                case_sources["missing-semicolon"], CONTROL, case_sources["unfinished-source"],
                case_sources["lambda-method-ref"], case_sources["record-only"],
            ), start=1)
        }
        result = run_worker(root / "mixed", pair_sources, set(pair_sources), {})
        statuses = [pair_status(pair) for pair in result["pairs"]]
        assert statuses.count("ok") == 3
        assert statuses.count("NOT_PARSED_A") == 1
        assert statuses.count("NOT_PARSED_B") == 5
        assert statuses.count("NOT_PARSED_BOTH") == 1
        print("\nMixed job pair statuses:", ", ".join(statuses))


if __name__ == "__main__":
    main()
