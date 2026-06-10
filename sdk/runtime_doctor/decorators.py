from functools import wraps
from typing import Callable, List, Optional, Dict, Any

TASK_REGISTRY: Dict[str, Dict[str, Any]] = {}


def service(
    name: str,
    biz_type: Optional[str] = None,
    dependencies: Optional[List[str]] = None,
    health_check: Optional[str] = None,
    owner: Optional[str] = None,
):
    """
    声明业务语义，给 Master AI 诊断使用。
    V0.1 不强制接入；接入后可通过函数元数据生成 manifest。
    """
    def deco(func: Callable):
        meta = {
            "name": name,
            "biz_type": biz_type or name,
            "dependencies": dependencies or [],
            "health_check": health_check,
            "owner": owner,
            "module": func.__module__,
            "function": func.__name__,
        }
        TASK_REGISTRY[name] = meta
        setattr(func, "__runtime_doctor__", meta)

        @wraps(func)
        def wrapper(*args, **kwargs):
            return func(*args, **kwargs)
        return wrapper
    return deco


def export_manifest() -> Dict[str, Any]:
    return {"services": list(TASK_REGISTRY.values())}
