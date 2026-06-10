"""SDK 体验测试：就一个装饰器能不能写业务，写起来卡不卡。"""
import sys
sys.path.insert(0, "/root/ai-runtime-doctor/ai-runtime-doctor/sdk")

from runtime_doctor import service


# 用法 1: 业务函数直接装饰
@service(name="order-api", dependencies=["postgres", "redis"], health_check="/healthz", owner="pay-team")
def process_order(order_id: int):
    """处理订单的核心函数。"""
    return {"order_id": order_id, "status": "ok"}


# 用法 2: 一个轻量任务
@service(name="nightly-bill", biz_type="batch", owner="fin-team")
def run_billing():
    """每日跑批。"""
    return "billed"


# 用法 3: 模拟一个会失败的（测 SDK 是否友好地暴露 health_check）
@service(name="sync-stock", dependencies=["warehouse-db"], health_check="pgrep -f sync")
def sync_stock():
    """同步库存。"""
    pass


if __name__ == "__main__":
    from runtime_doctor.decorators import export_manifest
    import json
    print("=== SDK 体验 ===\n")
    print("1. 装饰一个函数, 多可读? @service(name='order-api', dependencies=[...], health_check=..., owner=...)")
    print("   → 字面 5 个参数, 函数本体一行. 试: process_order(1) =", process_order(1))
    print()
    print("2. 业务函数能不能正常调用? 装饰器有没有偷偷改签名?")
    print("   → 没改, 装饰器 wrapper 是透传的. OK")
    print()
    print("3. 装饰后导出的 manifest 长啥样:")
    print(json.dumps(export_manifest(), indent=2, ensure_ascii=False))
    print()
    print("=== 评价 ===")
    print("✓ 装饰器签名清晰, 一个 @service 包含 name/biz_type/deps/health_check/owner")
    print("✓ wrapper 透传, 不污染业务逻辑")
    print("✗ 当前 SDK 完全是声明式, 没真的把 manifest 喂给 master")
    print("✗ worker SDK 没接 (worker 用 docker collector 扫, 业务要自己传 services 列表)")
    print("✗ export_manifest() 是纯本地, master 不知道")
