# Known-bug evaluation repository

Standalone local Git fixture repository: 25 seeded defects and 5 clean controls across Python, JavaScript, Java and C++. Each manifest entry includes the source digest, input contract, expected finding location/category/keywords, and expected review output. Patches simulate single-file additions from an empty base. No remote repository or real GitHub PR is created.

The original 25 seeded cases are retained from backend/tests/evaluation_cases.json. The clean controls test over-reporting. These tiny fixtures are not a full independent human-labeled real-world benchmark. Do not import or execute the intentionally unsafe source. Parent-project evaluation uses static source text only.

For submission, these files are included as ordinary project files rather than a Git submodule. The original local .git directory stays on the laptop and is not published. Manifest hashes and evaluation/fixture-commit.json keep fixture validation usable after a normal clone or source download.
