"""
流程：
1. 获取每月26至次月25日的项目信息
2. 根据项目信息获取合同信息
3. 根据合同信息获取货物明细
4. 计算各自需要的金额
5. 与上月数据进行比较
6. 结果写回宜搭

"""

import json
from pathlib import Path
from typing import Dict
import requests

from customs_prosperity.access_token import get_dingtalk_access_token
from customs_prosperity.get_monthly_projects import get_monthly_projects
from customs_prosperity.stock_details import get_project_info_by_contract_id, calc_amount

from customs_prosperity.utils import get_currency_list, now_ts_ms_tz_month
from customs_prosperity.purchase_cost import calc_purchase_cost


DINKTALK_APP_SECRET = "6Q866L81UPU4TY6NBOTYZBB28OUC3K1N7EM9LG91"    # 你的宜搭应用的 AppSecret
PROJECT_INFO_FORM_CODE = "FORM-TP866D91MJO5MFN08AMJGA8H52ZV3HPX6XRALD1"      # 你要查询的表单的 "编码" (在表单设置里找)

CONTRACT_DETAIL_FORM_CODE = "FORM-HT866U91JVN4V3LWAWXX5AYC8UG63K2N7EM9LQZ5"
CONTRACT_DETAIL_API_URL = "https://api.dingtalk.com/v2.0/yida/forms/instances/advances/queryAll"

CUSTOM_FORM_CODE = "FORM-96B170536BCF488EB3B506FA8D76BF449N5C"
CUSTOM_APP_TYPE = "APP_ULM9M0574QPH05CWQ0Z7"
CUSTOM_SYSTEM_TOKEN = "PQ566991UL9R0AS066W3Z6OYGQIJ28F9LIT4MY9"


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


# 往海关景气调查表写入一条数据
def create_yida_form_instance(
    access_token: str,
    app_type: str,
    system_token: str,
    user_id: str,
    form_uuid: str,
    form_data: dict,
) -> dict:

    url = "https://api.dingtalk.com/v2.0/yida/forms/instances"
    headers = {
        "Content-Type": "application/json",
        "x-acs-dingtalk-access-token": access_token
    }

    payload = {
        "appType": app_type,
        "systemToken": system_token,
        "userId": "551848422",
        "formUuid": form_uuid,
        "formDataJson": json.dumps(form_data, ensure_ascii=False),
    }

    try:
        response = requests.post(url, json=payload, headers=headers)
        data = response.json()

        # 判断是否成功（钉钉返回的业务字段）
        if response.status_code == 200 and data.get("result"):
            print("✅ 表单创建成功，ID：%s", data["result"])
            return {"success": True, "formInstanceId": data["result"]}
        else:
            print("⚠️ 表单创建失败，响应内容：%s", data)
            return {"success": False, "detail": data}

    except requests.exceptions.RequestException as e:
        print("❌ 网络请求失败：%s", e)
        return {"success": False, "error": str(e)}


def compare_months(curr: CalcResult, prev: CalcResult, threshold: float = 0.05) -> Dict[str, str]:
    """比较两个月，返回各项的趋势：持平/上升/下降"""
    def trend(prev_val: float, curr_val: float) -> str:
        # 上月为0：本月=0→持平；本月>0→上升（可按需改为特殊处理）
        if (prev_val or 0) == 0:
            return "持平" if (curr_val or 0) == 0 else "上升"
        pct = (curr_val - prev_val) / prev_val
        if abs(pct) <= threshold:
            return "持平"
        return "上升" if pct > 0 else "下降"

    return {
        "import_total_cny":       trend(prev.import_total_cny,       curr.import_total_cny),
        "short_term_total_cny":   trend(prev.short_term_total_cny,   curr.short_term_total_cny),
        "mid_long_term_total_cny":trend(prev.mid_long_term_total_cny,curr.mid_long_term_total_cny),
        "cost_cny":               trend(prev.cost_cny,               curr.cost_cny),
    }


def calc_all_stats(access_token, month):

    # 1. 获取项目信息
    contract_ids = get_monthly_projects(access_token, DINKTALK_APP_SECRET, PROJECT_INFO_FORM_CODE, month)
    
    # 2. 获取汇率
    currency = get_currency_list(access_token, month)

    # 4. 获取货物明细
    total_stock_list = []
    for item in (contract_ids or []):
        # 兼容：item 可能是 dict({'contract_id': ...})，也可能还是字符串
        if isinstance(item, dict):
            cid = item.get("contract_id") or item.get("id")
            sign_time = item.get("sign_time")
            sign_time_str = item.get("sign_time_str")
        else:
            cid = str(item)
            sign_time = None
            sign_time_str = None

        if not cid:
            # 没拿到合同号就跳过
            continue

        try:
            data = get_project_info_by_contract_id(
                cid, access_token, DINKTALK_APP_SECRET, CONTRACT_DETAIL_FORM_CODE
            ) or []

            # 确保是列表；如果你的函数返回的是 dict，需要从 table 里取
            if isinstance(data, dict):
                data = (data.get("formData") or {}).get("tableField_l7psgjt6", []) or []

            # 给每一行补充合同维度信息，便于后续统计/导出
            for row in data:
                if isinstance(row, dict):
                    row.setdefault("contract_id", cid)
                    if sign_time is not None:
                        row.setdefault("sign_time", sign_time)
                    if sign_time_str is not None:
                        row.setdefault("sign_time_str", sign_time_str)

            total_stock_list.extend(data)

        except Exception as e:
            print(f"⚠️ 合同 {cid} 处理失败：{e}")

    outfile = Path(f"total_stock_list_{month}.json")
    with outfile.open("w", encoding="utf-8") as f:
        json.dump(total_stock_list, f, ensure_ascii=False, indent=2)

    # 4. 统计 进口订单总额 短期订单总额 中长期订单总额
    result = calc_amount(total_stock_list, currency)

    print("{} 进口订单总额 短期订单总额 中长期订单总额：{}", month, result)

    # 5. 计算采购成本总额
    cost = calc_purchase_cost(access_token, month)
    cost_cny = cost['grand_total_cny']
    print("{} 采购成本总额：{}", month, cost_cny)

    # 返回当月的统计结果
    return CalcResult(
        month,
        result['import_total_cny'],
        result['short_term_total_cny'],
        result['mid_long_term_total_cny'],
        cost_cny
    )

# 在所有的函数调用中加一个月份参数，用于获取当月的数据
# month 格式：YYYY-MM

if __name__ == "__main__":

    # 1. 获取 access_token
    access_token = get_dingtalk_access_token()

    calc_result_07 = calc_all_stats(access_token, "2025-11")
    calc_result_08 = calc_all_stats(access_token, "2025-12")

    
    # 比较两个月
    comparison = compare_months(calc_result_08, calc_result_07)
    print("比较结果：", comparison)

    # 8. 结果写回宜搭
    form_data_07 = {
        "dateField_mesbie3v": now_ts_ms_tz_month("Asia/Shanghai", "2025-11-01"), # 统计月份
        "textField_mesc1vnc": str(calc_result_07.import_total_cny), # 本月进口订单总额
        "textField_mesc1vnd": str(calc_result_07.short_term_total_cny), # 本月短期订单总额
        "textField_mesc1vne": str(calc_result_07.mid_long_term_total_cny), # 本月中长期订单总额
        "textField_mesc1vnf": str(calc_result_07.cost_cny), # 本月采购成本总额

    }

    form_data_08 = {
        "dateField_mesbie3v": now_ts_ms_tz_month("Asia/Shanghai", "2025-12-01"), # 统计月份
        "radioField_mesc1vmz": comparison['import_total_cny'], # 企业本月新增【进口订单】与上月相比
        "radioField_mesc1vn2": comparison['short_term_total_cny'], # 企业本月新增进口【短期订单】与上月相比
        "radioField_mew6mp4j": comparison['mid_long_term_total_cny'], # 企业本月新增进口【中长期订单】与上月相比
        "radioField_mesc1vn3": comparison['cost_cny'], # 企业本月进口商品采购成本与上月相比
        "textField_mesc1vnc": str(calc_result_08.import_total_cny), # 本月进口订单总额
        "textField_mesc1vnd": str(calc_result_08.short_term_total_cny), # 本月短期订单总额
        "textField_mesc1vne": str(calc_result_08.mid_long_term_total_cny), # 本月中长期订单总额
        "textField_mesc1vnf": str(calc_result_08.cost_cny), # 本月采购成本总额
        "textField_mesc1vng": str(calc_result_07.import_total_cny), # 上月进口订单总额
        "textField_mesc1vni": str(calc_result_07.short_term_total_cny), # 上月短期订单总额
        "textField_mesc1vnk": str(calc_result_07.mid_long_term_total_cny), # 上月中长期订单总额
        "textField_mesc1vnm": str(calc_result_07.cost_cny), # 上月采购成本总额
    }

    resp = create_yida_form_instance(
        access_token,
        CUSTOM_APP_TYPE,
        CUSTOM_SYSTEM_TOKEN,
        "551848422",
        CUSTOM_FORM_CODE,
        form_data_08,
    )


     


