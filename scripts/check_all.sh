#!/usr/bin/env bash
# The checks the CI runs, in one command, on the Python you have.
#
#   bash scripts/check_all.sh
#
# Needs the packages named in AGENTS.md. CI repeats the tests on every
# supported Python version and also builds the package. Stops at the
# first failing step.

set -euo pipefail
cd "$(dirname "$0")/.."

PY="${PYTHON:-python3}"

step() { printf '\n== %s\n' "$*"; }

step "Repository checks"
"$PY" scripts/check_stale_files.py
"$PY" scripts/check_history_markers.py
"$PY" scripts/check_code_rules.py
"$PY" scripts/check_vendor_value_sets.py
"$PY" scripts/check_wire_names.py
"$PY" scripts/check_vendor_schema_enums.py
"$PY" scripts/check_private_data.py --all
"$PY" scripts/check_version_badge.py
"$PY" scripts/check_version_pin.py

step "ruff"
"$PY" -m ruff check roombapy_prime tools examples scripts

step "mypy (strict; examples and tools against their baseline)"
"$PY" -m mypy --strict roombapy_prime --exclude 'tests/'
"$PY" scripts/check_typing_baseline.py

step "Library tests with coverage"
"$PY" -m pytest roombapy_prime/tests/ -q --cov=roombapy_prime --cov-report=xml

step "Line coverage in every module"
"$PY" scripts/check_coverage_per_module.py coverage.xml

step "Tools tests"
"$PY" -m pytest tools/tests/ -q

printf '\nAll checks passed.\n'
