import importlib.util
from pathlib import Path

_SPEC = importlib.util.spec_from_file_location(
    "statusline", Path(__file__).resolve().parents[1] / "scripts" / "statusline.py"
)
statusline = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(statusline)


def test_context_tokens_sums_current_usage():
    data = {
        "context_window": {
            "current_usage": {
                "input_tokens": 1000,
                "cache_creation_input_tokens": 2000,
                "cache_read_input_tokens": 3000,
            }
        }
    }
    assert statusline._context_tokens(data) == 6000


def test_context_tokens_missing():
    assert statusline._context_tokens({}) is None


def test_git_branch_and_detached(tmp_path):
    git = tmp_path / ".git"
    git.mkdir()
    (git / "HEAD").write_text("ref: refs/heads/feature-x\n")
    assert statusline._git_branch({"cwd": str(tmp_path)}) == "feature-x"
    (git / "HEAD").write_text("0123456789abcdef\n")
    assert statusline._git_branch({"cwd": str(tmp_path)}).startswith("0123456")


def test_git_branch_worktree_file(tmp_path):
    real = tmp_path / "real_git"
    real.mkdir()
    (real / "HEAD").write_text("ref: refs/heads/wt\n")
    wt = tmp_path / "wt"
    wt.mkdir()
    (wt / ".git").write_text(f"gitdir: {real}\n")
    assert statusline._git_branch({"cwd": str(wt)}) == "wt"
