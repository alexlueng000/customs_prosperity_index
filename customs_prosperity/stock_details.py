import os
import json
import requests
from datetime import datetime
from typing import List, Dict, Any, Union

from dotenv import load_dotenv

import pandas as pd

load_dotenv()

APP_TYPE = "APP_R55Z1QDKMB0VILUQRNJA"            # 宜搭应用ID

CONTRACT_DETAIL_API_URL = "https://api.dingtalk.com/v2.0/yida/forms/instances/advances/queryAll"



# 根据合同号查询项目信息
def get_project_info_by_contract_id(contract_id: str, access_token: str, system_token: str, form_uuid: str):

    contract_search_conditions = [{
        "key": "textField_ky9zhf07",
        "value": contract_id,
        "type": "TEXT",
        "operator": "eq",
        "componentName": "TextField",
    }]

    
    headers = {
        "x-acs-dingtalk-access-token": access_token,
        "Content-Type": "application/json"
    }

    body = {
        "appType": APP_TYPE,             # 固定为 APP（宜搭应用）
        "systemToken": system_token,  # 宜搭 System Token
        "formUuid": form_uuid,
        "dataCreateFrom": 0,          # 可选：0=全部；1=我创建；2=我参与
        "userId": "571848422",           # 这里换成有权限访问该宜搭应用/表单的用户
        "searchCondition": json.dumps(contract_search_conditions, ensure_ascii=False),
     }

    try:
        resp = requests.post(CONTRACT_DETAIL_API_URL, headers=headers, data=json.dumps(body))
        # resp.raise_for_status()
        data = resp.json()
        data_list = data['data']
        latest_instance = max(
            data_list,
            key=lambda x: datetime.fromisoformat(x["modifiedTimeGMT"].replace("Z", "+00:00"))
        )

        # print("最新的一条：")
        # print(latest_instance)

        # 提取 tableField 的值 - 货物明细
        table_values = extract_table_values(latest_instance)

        allowed_values = {
            "国产(进口缴税)",
            "进口免税",
            "进口缴费(三方/四方)",
            "旧机电免税进口",
        }
        filtered_data = [
            row for row in table_values
            if row.get("selectField_l6x7xdrn") in allowed_values
        ]

        return filtered_data

    except requests.HTTPError as e:
        print(f"❌ HTTP错误：{e}，响应：{getattr(e.response, 'text', '')}")
    except Exception as e:
        print(f"❌ 请求失败：{e}")


# 提取 tableField 的值 - 货物明细
def extract_table_values(instance, table_field="tableField_l7psgjt6"):
    """从单个 instance 提取 tableField 的值，返回一个列表"""
    form_data = instance.get("formData", {})
    table_data = form_data.get(table_field, [])
    if not isinstance(table_data, list):
        return []
    return table_data


THREE_MONTHS_MS = 90 * 24 * 60 * 60 * 1000  # 约 3 个月

def _to_float(x) -> float:
    try:
        if x is None or x == "":
            return 0.0
        return float(x)
    except Exception:
        return 0.0

def _row_amount(row: Dict[str, Any]) -> float:
    """
    取一行的金额，优先顺序：
    numberField_l7psgjt5
    （支持 *_value 的字符串字段）
    """
    return _to_float(row.get("numberField_l7psgjt5"))

def _to_cny(amount: float, code: str, currency: Dict[str, Any]) -> float:
    """
    将指定币种金额换算成人民币。
    约定：currency 映射的值为“每100外币兑人民币”的牌价（如 USD:717.35, JPY:4.9064）。
    """
    if amount <= 0:
        return 0.0
    if not code:
        return amount  # 没币种就当作已是 CNY
    code = str(code).strip().upper()
    if code in ("CNY", "RMB", "CNH"):
        return amount
    rate = currency.get(code)
    rate = _to_float(rate)
    if rate <= 0:
        # 找不到汇率，保守按已是 CNY 处理，或按需改为跳过
        return amount
    # 牌价按 100 外币单位 → 人民币
    return amount * (rate / 100.0)

# def _is_import(row: Dict[str, Any]) -> bool:
#     return row.get("selectField_l6x7xdrn") in ALLOWED_IMPORT_STATUS

def _is_mid_long(row: Dict[str, Any]) -> bool:
    """
    中长期定义：dateField_m03ak2nq 与 sign_time 相差 > 3 个月；
    若 dateField_m03ak2nq 取不到（键不存在或为空），则视为短期。
    """
    sign_ts = _to_float(row.get("sign_time"))
    plan_ts = _to_float(row.get("dateField_m03ak2nq"))  # 可能不存在
    if not sign_ts or not plan_ts:
        return False  # 缺计划时间 → 短期
    return (plan_ts - sign_ts) > THREE_MONTHS_MS




# 计算金额 进口订单总额 短期订单总额 中长期订单总额
def calc_amount(stock_list: List[Dict[str, Any]], currency: Dict[str, Any]) -> Dict[str, Any]:
    """
    计算金额汇总：
      - import_total_cny    进口订单总额（人民币）
      - short_total_cny     短期订单总额（人民币）
      - midlong_total_cny   中长期订单总额（人民币）
    说明：
      * 金额来源见 _row_amount()
      * 币种按每 100 外币兑人民币的牌价换算（CNY 按 1）
      * “短期/中长期”仅基于行内 sign_time 与 dateField_m03ak2nq 判断
      * 若行的进口标识(selectField_l6x7xdrn)不在允许集合内，可按需决定是否计入。
        这里的实现：进口总额只统计“允许集合”内的行；短/中长期也只统计这些行。
    """
    import_total = 0.0
    short_total = 0.0
    midlong_total = 0.0

    for row in stock_list or []:
        if not isinstance(row, dict):
            continue

        amt = _row_amount(row)
        ccy = row.get("selectField_l7jukdrw_id")  # 币种，如 USD / EUR / CNY
        amt_cny = _to_cny(amt, ccy, currency)

        import_total += amt_cny

        if _is_mid_long(row):
            midlong_total += amt_cny
        else:
            short_total += amt_cny

    # 四舍五入到分
    return {
        "import_total_cny": round(import_total, 2),
        "short_term_total_cny": round(short_total, 2),
        "mid_long_term_total_cny": round(midlong_total, 2),
    }
 