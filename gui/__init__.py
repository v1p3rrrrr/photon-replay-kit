from pathlib import Path

KIT = Path(__file__).resolve().parent.parent


class UserError(Exception):
    pass