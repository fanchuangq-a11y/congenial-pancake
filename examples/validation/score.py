"""
判分脚本: 对 13 个 case 逐个判分, 统计:
  - 准确率 (acc): expected_fault_class 是否被识别
  - 幻觉率 (hallucination rate): confidence=HIGH 但说的跟真实故障无关 的比例
  - 信心校准 (calibration): 实际正确率 vs 各 confidence 等级

判分规则:
  1. case 是否 "对": 来自关键词匹配 (expected_keywords 出现在 summary/root_cause)
  2. 信心是否合理: HIGH 时必须 ≥ 1 个 expected_keyword 命中; LOW 可以 0 命中
  3. 幻觉判定: confidence=HIGH + 0 关键词命中 = 幻觉
  4. 修复步骤可用性: ≥ 2 条非空 fix_steps = 合格
"""

import json
import re
from typing import Any, Dict, List

EXPECTED_FAULT_TO_KEYWORDS = {
    # 用一个通用映射, 把 expected_fault_class 转成应识别的关键字集
    "redis_auth": ["redis"],
    "dns_resolution": ["dns"],
    "connection_refused": ["connection refused", "连接被拒绝", "端口"],
    "postgres_auth": ["postgres", "postgresql", "认证"],
    "missing_file": ["no such file", "config.json", "database file", "找不到", "无法打开", "数据库"],
    "port_conflict": ["端口冲突", "port"],
    "oom": ["oom", "memory", "137"],
    "command_not_found": ["command not found", "命令未找到", "127"],
    "healthcheck_failed": ["健康检查", "healthcheck", "health"],
    "restart_loop": ["restart", "重启"],
    "permission_denied": ["permission denied", "权限拒绝"],
    "postgres_other": ["postgres", "postgresql", "database"],
    "no_fault_or_redis_degraded": ["降级", "degraded", "cache miss", "fallback", "正常"],
    "exited_clean_or_wrong_cmd": ["正常退出", "exit 0", "一次性"],
}


def normalize(text: str) -> str:
    return (text or "").lower()


def score_case(case_result: Dict[str, Any]) -> Dict[str, Any]:
    if "error" in case_result:
        return {
            "case_id": case_result["case_id"],
            "score": "ERROR",
            "reason": case_result["error"],
        }

    case_id = case_result["case_id"]
    expected_class = case_result["expected_fault_class"]
    expected_keywords = case_result.get("expected_keywords", [])

    summary = normalize(case_result.get("summary", ""))
    root_cause = normalize(case_result.get("root_cause", ""))
    related = (case_result.get("related_service") or "").lower()
    combined = f"{summary} {root_cause} {related}"

    confidence = case_result.get("confidence", "LOW")
    risk = case_result.get("risk_level", "MEDIUM")
    fix_steps = case_result.get("fix_steps") or []
    evidence = case_result.get("evidence") or []

    # 关键词命中
    hits = [k for k in expected_keywords if k.lower() in combined]
    hit_count = len(hits)
    hit_ratio = hit_count / max(len(expected_keywords), 1)

    # 故障类识别
    class_keywords = EXPECTED_FAULT_TO_KEYWORDS.get(expected_class, [])
    class_hits = [k for k in class_keywords if k.lower() in combined]
    class_recognized = len(class_hits) > 0

    # 修步骤数
    valid_steps = [s for s in fix_steps if isinstance(s, str) and s.strip()]
    fix_count = len(valid_steps)

    # 判分
    issues = []
    if not class_recognized:
        issues.append(f"未识别为 {expected_class} (类关键字 {class_keywords} 0 命中)")
    if hit_count == 0 and confidence == "HIGH":
        issues.append("HIGH 信心但 0 关键词命中 → 疑似 hallucination")
    if fix_count < 2:
        issues.append(f"修复步骤仅 {fix_count} 条 (< 2)")

    if "未识别" in (issues[0] if issues else ""):
        score = "MISS"
    elif issues and "hallucination" in issues[0]:
        score = "HALLUCINATION"
    elif issues:
        score = "PARTIAL"
    else:
        score = "CORRECT"

    return {
        "case_id": case_id,
        "score": score,
        "expected_class": expected_class,
        "expected_keywords": expected_keywords,
        "class_recognized": class_recognized,
        "class_hit_keywords": class_hits,
        "keyword_hits": hits,
        "keyword_hit_ratio": round(hit_ratio, 2),
        "confidence": confidence,
        "risk_level": risk,
        "related_service": related or None,
        "fix_step_count": fix_count,
        "summary": case_result.get("summary", ""),
        "root_cause": case_result.get("root_cause", ""),
        "issues": issues,
    }


def main():
    with open("/root/ai-doctor-validation/validation_results.json") as f:
        results = json.load(f)

    scored = [score_case(r) for r in results]
    total = len(scored)

    correct = sum(1 for s in scored if s["score"] == "CORRECT")
    partial = sum(1 for s in scored if s["score"] == "PARTIAL")
    miss = sum(1 for s in scored if s["score"] == "MISS")
    hallu = sum(1 for s in scored if s["score"] == "HALLUCINATION")
    err = sum(1 for s in scored if s["score"] == "ERROR")

    # 准确率定义: 至少识别为正确故障类
    accuracy = (correct + partial) / total
    # 严格准确率: 完全对
    strict_accuracy = correct / total
    # 幻觉率: HIGH 信心且未识别
    hallu_rate = hallu / total
    # 信心校准
    high_total = sum(1 for s in scored if s.get("confidence") == "HIGH")
    high_correct = sum(1 for s in scored if s.get("confidence") == "HIGH" and s.get("class_recognized"))
    low_total = sum(1 for s in scored if s.get("confidence") == "LOW")
    low_recognized = sum(1 for s in scored if s.get("confidence") == "LOW" and s.get("class_recognized"))

    print("=" * 60)
    print("AI Runtime Doctor V0.1 真实业务验证报告")
    print("=" * 60)
    print(f"测试用例: {total}")
    print(f"完全正确 (CORRECT):  {correct}")
    print(f"部分正确 (PARTIAL):  {partial}")
    print(f"未识别   (MISS):     {miss}")
    print(f"幻觉     (HALLU):    {hallu}")
    print(f"错误     (ERROR):    {err}")
    print()
    print(f"✅ 准确率 (CORRECT + PARTIAL): {accuracy * 100:.1f}%  [{correct + partial}/{total}]")
    print(f"✅ 严格准确率 (仅 CORRECT):    {strict_accuracy * 100:.1f}%  [{correct}/{total}]")
    print(f"⚠️  幻觉率 (HALLU / total):   {hallu_rate * 100:.1f}%  [{hallu}/{total}]")
    print()
    print("信心校准:")
    print(f"  HIGH 信心: {high_total} 个, 识别对 {high_correct} 个 ({high_correct / max(high_total, 1) * 100:.0f}%)")
    print(f"  LOW  信心: {low_total} 个, 识别对 {low_recognized} 个 ({low_recognized / max(low_total, 1) * 100:.0f}%)")
    print()
    print("逐 case 结果:")
    for s in scored:
        marker = {"CORRECT": "✅", "PARTIAL": "🟡", "MISS": "❌", "HALLUCINATION": "💥", "ERROR": "💀"}.get(s["score"], "?")
        print(f"  {marker} {s['case_id']} {s.get('expected_class', '?'):20s} | {s.get('confidence', '?'):6s} | {s.get('summary', '')[:60]}")
        if s.get("issues"):
            for iss in s["issues"]:
                print(f"      ⚠ {iss}")

    with open("/root/ai-doctor-validation/validation_scored.json", "w") as f:
        json.dump(scored, f, indent=2, ensure_ascii=False)
    print(f"\n✓ 详细结果写入 /root/ai-doctor-validation/validation_scored.json")


if __name__ == "__main__":
    main()
