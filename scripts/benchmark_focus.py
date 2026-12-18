"""Measure synthetic workloads. Optionally compare with a trusted original checkout."""
import argparse
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from statistics import median
import sys
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests"), str(ROOT / "Escritura_Inteligente")]

import accounting
import workspace
from test_accounting import approve, chart, conn, decision, document
from test_fpa import db, doc


def original(root, name):
    spec = spec_from_file_location("baseline_" + name, root / (name + ".py"))
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def compare(label, connection, calls, repeats):
    expected = None
    for version, call in calls:
        result = call()
        if expected is not None and result != expected:
            raise AssertionError(f"Respostas divergentes em {label}")
        expected = result
        timings = []
        for _ in range(repeats):
            statements = []
            connection.set_trace_callback(statements.append)
            try:
                start = perf_counter()
                call()
                timings.append(1000 * (perf_counter() - start))
            finally:
                connection.set_trace_callback(None)
        print(f"{label} | {version} | {len(statements)} SQL | {median(timings):.2f} ms")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--original", type=Path, help="Pasta confiável da mesma versão RC5")
    args = parser.parse_args()
    versions = [("atual", accounting, workspace)]
    if args.original:
        versions.insert(0, ("original", original(args.original, "accounting"),
                            original(args.original, "workspace")))

    # The existing test fixtures provide the same isolated in-memory schemas.
    accounting_fixture = conn.__wrapped__()
    dashboard_fixture = db.__wrapped__()
    try:
        c = next(accounting_fixture)
        ch = chart(c)
        rows = [(f"PAGAMENTO CLIENTE {i % 200}", "20.00") for i in range(1000)]
        ident, run, ids = document(c, rows=rows)
        approve(c, ident, ch, run, *[decision(t) for t in ids[:30]])
        rules = [(str(i), f"PAGAMENTO CLIENTE {i}", "120", "similar") for i in range(150)]
        rules.extend([("a", "CLIENTE 9", "120", "contains"), ("b", "CLIENTE 9", "354", "contains")])
        c.executemany("INSERT INTO rules VALUES(?,'c','b',?,'',1,'8',?,'active',?)", rules)
        for generate in (True, False):
            calls = []
            for name, module, _ in versions:
                service = module.AccountingService(c, "alice")
                calls.append((name, lambda s=service, g=generate: s.suggestions(ident, ch, g)))
            compare("Sugestões" if generate else "Consulta", c, calls, 5)

        dashboard = next(dashboard_fixture)
        for i in range(180):
            doc(dashboard, f"doc{i:03d}-", "2026-12-02", ["2.00"] * 100)
        for filters in ({}, {"q": "doc02", "page": 2, "page_size": 3}, {"page": 100},
                        {"competence": "2026-12"}, {"bank": "b2"}, {"status": "reconciled"}):
            results = [module.overview(dashboard, "alice", "c", **filters) for _, _, module in versions]
            if results[0] != results[-1]:
                raise AssertionError(f"Painel divergente com {filters}")
        calls = [(name, lambda m=module: m.overview(dashboard, "alice", "c", page_size=25))
                 for name, _, module in versions]
        compare("Painel", dashboard, calls, 7)
    finally:
        accounting_fixture.close()
        dashboard_fixture.close()


if __name__ == "__main__":
    main()
