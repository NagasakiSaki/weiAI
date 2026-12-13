"""Offline training advisor with optional external LLM adapter (M7.7)."""
from __future__ import annotations

import json
import os
from typing import Any
from urllib.error import URLError
from urllib.request import Request, urlopen

from .analyzer import FAILURE_TYPES


def offline_recommendations(
    *,
    latest_model: dict[str, Any] | None,
    failure_summary: dict[str, Any] | None,
    quality_history: list[dict[str, Any]] | None,
) -> dict[str, Any]:
    """Generate actionable, strictly offline training recommendations."""
    history = quality_history or []
    last = history[-1] if history else None
    diag = (last or {}).get("diagnosis") or {}
    status = diag.get("status", "exploring")

    best_rate = 0.0
    if latest_model:
        best_rate = float(latest_model.get("bestRate") or 0.0)
    elif last:
        best_rate = float(last.get("historicalBestRate") or last.get("currentBestRate") or 0.0)

    breakdown = (failure_summary or {}).get("breakdown") or []
    top_failures = [
        f"{item.get('label', FAILURE_TYPES.get(item.get('type', ''), ''))}({item.get('share', 0)}%)"
        for item in breakdown[:3]
    ]
    weak_stages = [w["stage"] for w in (failure_summary or {}).get("weakStages") or []][:2]
    weak_bosses = [w["boss"] for w in (failure_summary or {}).get("weakBosses") or []][:2]

    hypotheses: list[str] = []
    actions: list[dict[str, Any]] = []

    if status in ("plateau", "local_optimum", "ineffective_repeat", "identical_policy"):
        hypotheses.append("当前策略在局部参数空间收敛，建议提高探索比例并切换至未解决的高频失败场景。")
        actions.append({
            "action": "boost_exploration",
            "label": "提高探索率并引入参数变异",
            "reason": diag.get("label", "平台期"),
        })
    elif status == "overfitting":
        hypotheses.append("筛选集表现显著高于独立验证集，建议扩大复选与验证局数并收紧正则化。")
        actions.append({
            "action": "increase_validation",
            "label": "增大验证样本并收紧晋级阈值",
            "reason": "降低过拟合风险",
        })

    if breakdown:
        top = breakdown[0]["type"]
        if top == "boss_dps_insufficient":
            hypotheses.append("Boss 决战输出不足是首要瓶颈，应强化 R12-14 站位搜索、核心装备分配与 6 维多利亚/高阶核成型。")
            actions.append({"action": "focus_boss", "label": "专项强化 Boss 站位与配装", "target": top})
        elif top in ("midgame_hp_bleed", "early_economy_collapse"):
            hypotheses.append("中前期保血与经济节奏失衡导致未能进入决战，需优化 R4-R10 过渡牌评分与升店时机。")
            actions.append({"action": "focus_midgame", "label": "专项优化前中期过渡与升店节奏", "target": top})
        elif top == "positioning_error":
            hypotheses.append("部分地图存在多路出怪或 Boss 巡逻覆盖不足，应开启多步换位与朝向联合搜索。")
            actions.append({"action": "focus_positioning", "label": "增强多单位换位与朝向联合搜索", "target": top})
        else:
            hypotheses.append(f"主要失利集中于 {FAILURE_TYPES.get(top, top)}，下一轮课程将优先采样对应对局反事实回溯。")
            actions.append({"action": "focus_curriculum", "label": f"课程聚焦：{FAILURE_TYPES.get(top, top)}", "target": top})

    if best_rate < 50.0:
        next_goal = "target_50"
        recommended_preset = "deep" if best_rate >= 30.0 else "standard"
        summary = (
            f"当前最佳通关率 {best_rate:.2f}%（距 50% 目标仍差 {max(0.0, 50.0 - best_rate):.2f}%）。"
            + (f" 主要失分点：{'、'.join(top_failures)}。" if top_failures else "")
        )
    else:
        next_goal = "consolidate"
        recommended_preset = "standard"
        summary = f"已达到 {best_rate:.2f}% 通关率，建议继续使用大样本独立验证巩固稳定性并针对弱势 Boss 专项提升。"

    return {
        "source": "offline",
        "bestRate": round(best_rate, 2),
        "status": status,
        "statusLabel": diag.get("label", "正常"),
        "summary": summary,
        "topFailures": top_failures,
        "weakStages": weak_stages,
        "weakBosses": weak_bosses,
        "hypotheses": hypotheses,
        "suggestedActions": actions,
        "recommendedConfig": {
            "goal": next_goal,
            "preset": recommended_preset,
            "resourceMode": "balanced",
        },
    }


def optional_llm_advice(
    report: dict[str, Any],
    *,
    allow_external: bool = False,
    timeout: float = 12.0,
) -> dict[str, Any]:
    """Optional OpenAI-compatible external advisor. Never runs unless explicitly opted-in and configured."""
    base = offline_recommendations(
        latest_model=report.get("model"),
        failure_summary=report.get("failures"),
        quality_history=report.get("history"),
    )
    if not allow_external:
        return base

    endpoint = os.environ.get("WEIAI_LLM_ENDPOINT", "").strip()
    api_key = os.environ.get("WEIAI_LLM_API_KEY", "").strip()
    model_name = os.environ.get("WEIAI_LLM_MODEL", "gpt-4o-mini").strip()
    if not endpoint or not api_key:
        base["externalNote"] = "未检测到 WEIAI_LLM_ENDPOINT / WEIAI_LLM_API_KEY，已自动使用离线分析。"
        return base

    sanitized = {
        "bestRate": base["bestRate"],
        "status": base["statusLabel"],
        "topFailures": base["topFailures"],
        "weakStages": base["weakStages"],
        "weakBosses": base["weakBosses"],
        "recentRounds": (report.get("history") or [])[-3:],
    }
    payload = {
        "model": model_name,
        "temperature": 0.2,
        "messages": [
            {
                "role": "system",
                "content": "你是卫戍协议 AI 训练分析助手。根据统计摘要给出简洁的中文研究假设与下一轮训练建议（纯文本 JSON 摘要）。",
            },
            {"role": "user", "content": json.dumps(sanitized, ensure_ascii=False)},
        ],
    }
    req = Request(
        endpoint,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urlopen(req, timeout=timeout) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        text = body["choices"][0]["message"]["content"]
        base["source"] = "external+offline"
        base["externalAnalysis"] = text
    except (URLError, KeyError, IndexError, ValueError, OSError) as exc:
        base["externalNote"] = f"外部分析调用失败（已回退离线分析）：{type(exc).__name__}"
    return base
