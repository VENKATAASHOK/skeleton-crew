#!/usr/bin/env python3
"""Run the Skeleton Crew test suite. Standard library only.

Usage: python3 tests/run_tests.py [-v]
Exit code 0 when every test passes, 1 otherwise.
"""
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "scripts")
TESTS = os.path.join(ROOT, "tests")


def main() -> int:
    if SCRIPTS not in sys.path:
        sys.path.insert(0, SCRIPTS)
    verbosity = 2 if "-v" in sys.argv[1:] else 1
    suite = unittest.defaultTestLoader.discover(TESTS, pattern="test_*.py", top_level_dir=TESTS)
    result = unittest.TextTestRunner(verbosity=verbosity).run(suite)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main())
