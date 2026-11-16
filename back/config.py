import os

TRUE_VALUES = {"1", "true", "yes", "on"}


def env_str(name: str, default: str = "") -> str:
    return (os.environ.get(name) or default).strip()


def env_bool(name: str, default: bool = False) -> bool:
    value = env_str(name)
    if not value:
        return default
    return value.lower() in TRUE_VALUES


def env_int(name: str, default: int) -> int:
    try:
        return int(env_str(name))
    except ValueError:
        return default
