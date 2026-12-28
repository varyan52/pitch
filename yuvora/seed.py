"""Thin backwards-compatible entrypoint for `python seed.py` and `import seed`."""

from scripts.seed import DEMO_UPI_HANDLE, _dev_hash, get_or_create_user, seed

__all__ = ["DEMO_UPI_HANDLE", "_dev_hash", "get_or_create_user", "seed"]

if __name__ == "__main__":
    seed()
