import os
from datetime import datetime
from typing import Optional, Dict, Any

from fastapi import FastAPI, HTTPException, Query
from pydantic import BaseModel, Field

from customs_prosperity.access_token import get_dingtalk_access_token
from customs_prosperity.get_monthly_projects import get_monthly_projects
from customs_prosperity.stock_details import get_project_info_by_contract_id, calc_amount
from customs_prosperity.utils import get_currency_list, now_ts_ms_tz_month
from customs_prosperity.purchase_cost import calc_purchase_cost

import json
from pathlib import Path
import requests


# -------------------------
# 环境变量（别再写死在代码里）
# -------------------------
DINKTALK_APP_SECRET = os.getenv("DINKTALK_APP_SECRET", "")
PROJECT_INFO_FORM_CODE = os.getenv("PROJECT_INFO_FORM_CODE", "")
CONTRACT_DETAIL_FORM_CODE = os.getenv("CONTRACT_DETAIL_FORM_CODE", "")

CUSTOM_FORM_CODE = os.getenv("CUSTOM_FORM_CODE", "")
CUSTOM_APP_TYPE = os.getenv("CUSTOM_APP_TYPE", "")
CUSTOM_SYSTEM_TOKEN = os.getenv("CUSTOM_SYSTEM_TOKEN", "")
DEFAULT_USER_ID = os.getenv("DINGTALK_USER_ID", "551848422")

RUN_STATS_TOKEN = os.getenv("RUN_STATS_TOKEN", "")

if not all([DINKTALK_APP_SECRET, PROJECT_INFO_FORM_CODE, CONTRACT_DETAIL_FORM_CODE, CUSTOM_FORM_CODE, CUSTOM_APP_TYPE, CUSTOM_SYSTEM_TOKEN]):
    # 你也可以改成启动时强制报错，这里先留着给你提醒
    pass


# -------------------------
# 原有类/函数：轻微修正
# -------------------------
class CalcResult:
    def __init__(self, month, import_total_cny, short_term_total_cny, mid_long_term_total_cny, cost_cny):
        self.month = month
        self.import_total_cny = import_total_cny
        self.short_term_total_cny = short_term_total_cny
        self.mid_long_term_total_cny = mid_long_term_total_cny
        self.cost_cny = cost_cny

    def to_dict(self):
        return {
            "month": self.month,
            "import_total_cny": self.import_total_cny,
            "short_term_total_cny": self.short_term_total_cny,
            "mid_long_term_total_cny": self.mid_long_term_total_cny,
            "cost_cny": self.cost_cny
        }


def create_yida_form_instance(
    access_token: str,
    app_type: str,
    system_token: str,
    user_id: str,
    form_uuid: str,
    form_data: dict,
) -> dict:
    """往宜搭表单创建一条实例"""
    url = "https://api.dingtalk.com/v2.0/yida/forms/instances"
    headers = {
        "Content-Type": "application/json",
        "x-acs-dingtalk-access-token": access_token
    }

    payload = {
        "appType": app_type,
        "systemToken": system_token,
        "userId": user_id,  # 修正：不再写死
        "formUuid": form_uuid,
        "formDataJson": json.dumps(form_data, ensure_ascii=False),
    }

    try:
        response = requests.post(url, json=payload, headers=headers, timeout=60)
        data = response.json()

        if response.status_code == 200 and data.get("result"):
            return {"success": True, "formInstanceId": data["result"]}
        return {"success": False, "detail": data}

    except requests.exceptions.RequestException as e:
        return {"success": False, "error": str(e)}


def compare_months(curr: CalcResult, prev: CalcResult, threshold: float = 0.05) -> Dict[str, str]:
    def trend(prev_val: float, curr_val: float) -> str:
        if (prev_val or 0) == 0:
            return "持平" if (curr_val or 0) == 0 else "上升"
        pct = (curr_val - prev_val) / prev_val
        if abs(pct) <= threshold:
            return "持平"
        return "上升" if pct > 0 else "下降"

    return {
        "import_total_cny":        trend(prev.import_total_cny,        curr.import_total_cny),
        "short_term_total_cny":    trend(prev.short_term_total_cny,    curr.short_term_total_cny),
        "mid_long_term_total_cny": trend(prev.mid_long_term_total_cny, curr.mid_long_term_total_cny),
        "cost_cny":                trend(prev.cost_cny,                curr.cost_cny),
    }


def calc_all_stats(access_token: str, month: str) -> CalcResult:
    # 1. 获取项目信息
    contract_ids = get_monthly_projects(access_token, DINKTALK_APP_SECRET, PROJECT_INFO_FORM_CODE, month)

    # 2. 汇率
    currency = get_currency_list(access_token, month)

    # 3. 合同货物明细聚合
    total_stock_list = []
    for item in (contract_ids or []):
        if isinstance(item, dict):
            cid = item.get("contract_id") or item.get("id")
            sign_time = item.get("sign_time")
            sign_time_str = item.get("sign_time_str")
        else:
            cid = str(item)
            sign_time = None
            sign_time_str = None

        if not cid:
            continue

        data = get_project_info_by_contract_id(
            cid, access_token, DINKTALK_APP_SECRET, CONTRACT_DETAIL_FORM_CODE
        ) or []

        if isinstance(data, dict):
            data = (data.get("formData") or {}).get("tableField_l7psgjt6", []) or []

        for row in data:
            if isinstance(row, dict):
                row.setdefault("contract_id", cid)
                if sign_time is not None:
                    row.setdefault("sign_time", sign_time)
                if sign_time_str is not None:
                    row.setdefault("sign_time_str", sign_time_str)

        total_stock_list.extend(data)

    # 4. 可选：落盘（建议在服务端关闭或加开关，否则磁盘会被写爆）
    # outfile = Path(f"total_stock_list_{month}.json")
    # outfile.write_text(json.dumps(total_stock_list, ensure_ascii=False, indent=2), encoding="utf-8")

    # 5. 统计金额
    result = calc_amount(total_stock_list, currency)

    # 6. 采购成本
    cost = calc_purchase_cost(access_token, month)
    cost_cny = cost.get("grand_total_cny", 0)

    return CalcResult(
        month,
        result.get("import_total_cny", 0),
        result.get("short_term_total_cny", 0),
        result.get("mid_long_term_total_cny", 0),
        cost_cny,
    )


def month_shift(yyyy_mm: str, delta_months: int) -> str:
    """把 YYYY-MM 往前/后挪 delta_months（月）"""
    dt = datetime.strptime(yyyy_mm + "-01", "%Y-%m-%d")
    y = dt.year
    m = dt.month + delta_months
    while m <= 0:
        y -= 1
        m += 12
    while m >= 13:
        y += 1
        m -= 12
    return f"{y:04d}-{m:02d}"


def current_month_shanghai() -> str:
    # 你现有 now_ts_ms_tz_month 用在写回表单，这里取“当前月份”用最简单的方式
    # 如果你要严格按 Asia/Shanghai 当前月，可自行改成 pytz/zoneinfo
    return datetime.now().strftime("%Y-%m")


# -------------------------
# FastAPI 部分
# -------------------------
app = FastAPI(title="Customs Prosperity Stats API")


class RunStatsRequest(BaseModel):
    month: Optional[str] = Field(default=None, description="统计月份 YYYY-MM；不传则取当前月")
    threshold: float = Field(default=0.05, ge=0, le=1, description="趋势判定阈值，例如 0.05 表示±5%内持平")
    write_back: bool = Field(default=True, description="是否写回宜搭")
    user_id: str = Field(default=DEFAULT_USER_ID, description="宜搭 userId")


@app.get("/stats/run")
def run_stats(token: str = Query(...)) -> Dict[str, Any]:

    if not RUN_STATS_TOKEN or token != RUN_STATS_TOKEN:
        raise HTTPException(status_code=403, detail="Forbidden")
        
    month = current_month_shanghai()
    prev_month = month_shift(month, -1)

    access_token = get_dingtalk_access_token()
    if not access_token:
        raise HTTPException(status_code=500, detail="Failed to get DingTalk access token")

    # 计算两个月
    prev = calc_all_stats(access_token, prev_month)
    curr = calc_all_stats(access_token, month)

    comparison = compare_months(curr, prev)

    # 组装宜搭写回数据（你原逻辑只写当月那条，这里保持一致：写回当月，包含上月对比）
    form_data_curr = {
        "dateField_mesbie3v": now_ts_ms_tz_month("Asia/Shanghai", f"{month}-01"),

        "radioField_mesc1vmz": comparison["import_total_cny"],
        "radioField_mesc1vn2": comparison["short_term_total_cny"],
        "radioField_mew6mp4j": comparison["mid_long_term_total_cny"],
        "radioField_mesc1vn3": comparison["cost_cny"],

        "textField_mesc1vnc": str(curr.import_total_cny),
        "textField_mesc1vnd": str(curr.short_term_total_cny),
        "textField_mesc1vne": str(curr.mid_long_term_total_cny),
        "textField_mesc1vnf": str(curr.cost_cny),

        "textField_mesc1vng": str(prev.import_total_cny),
        "textField_mesc1vni": str(prev.short_term_total_cny),
        "textField_mesc1vnk": str(prev.mid_long_term_total_cny),
        "textField_mesc1vnm": str(prev.cost_cny),
    }

    
    write_resp = create_yida_form_instance(
        access_token=access_token,
        app_type=CUSTOM_APP_TYPE,
        system_token=CUSTOM_SYSTEM_TOKEN,
        user_id=DEFAULT_USER_ID,
        form_uuid=CUSTOM_FORM_CODE,
        form_data=form_data_curr,
    )
    if not write_resp.get("success"):
        raise HTTPException(status_code=502, detail={"msg": "Write back to Yida failed", "resp": write_resp})

    return {
        "success": True,
        "month": month,
        "prev_month": prev_month,
        "current": curr.to_dict(),
        "previous": prev.to_dict(),
        "comparison": comparison,
        "write_back": write_resp,
    }
