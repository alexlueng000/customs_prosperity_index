import os
import json
import requests
from datetime import datetime, date, timedelta, timezone
from typing import List, Dict, Any, Union
import pandas as pd

from customs_prosperity.utils import get_currency_list, last26_to_this25_ms_for

from dotenv import load_dotenv

try:
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
except Exception:
    ZoneInfo = None
    class ZoneInfoNotFoundError(Exception): pass


load_dotenv()

APP_TYPE = "APP_R55Z1QDKMB0VILUQRNJA"            # 宜搭应用ID
FORM_CODE = "FORM-3F01213FBF3F41718134AC4D3992B1988MCG"
SYSTEM_TOKEN = "6Q866L81UPU4TY6NBOTYZBB28OUC3K1N7EM9LG91"
PROJECT_INFO_API_URL = "https://api.dingtalk.com/v2.0/yida/forms/instances/advances/queryAll"

def write_rows_to_excel_no_header(rows: List[Dict[str, Any]], out_path: str = "export/货物明细.xlsx") -> str:
    """
    将 rows(list[dict]) 写入 Excel，不写表头（只有数据行）。
    """
    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    if not rows:
        # 空数据也输出一份空文件
        pd.DataFrame().to_excel(out_path, index=False, header=False)
        return out_path

    df = pd.DataFrame(rows)
    df.to_excel(out_path, index=False, header=False)  # 🚩 不输出表头
    return out_path


# 计算采购成本总额
def get_purchase_cost(access_token, month):
    """
    access_token: x-acs-dingtalk-access-token
    system_token: 宜搭应用的 System Token（不是钉钉 appSecret）
    form_uuid:    FORM-xxxxx（宜搭表单UUID）
    user_id_type: "userId" | "openId" | "unionId"
    """
    headers = {
        "x-acs-dingtalk-access-token": access_token,
        "Content-Type": "application/json"
    }

    search_conditions = [{
        "key": "dateField_ltzg0wnl",
        "value": last26_to_this25_ms_for(month),  # 2025-06-26 00:00:00 ~ 2025-07-25 23:59:59.999, 这个暂时写死，后面需要动态计算
        "type": "DOUBLE",
        "operator": "between",
        "componentName": "DateField"
    }]

    body = {
        "appType": APP_TYPE,             # 固定为 APP（宜搭应用）
        "systemToken": SYSTEM_TOKEN,  # 宜搭 System Token
        "formUuid": FORM_CODE,
        "dataCreateFrom": 0,          # 可选：0=全部；1=我创建；2=我参与
        "userId": "571848422",           # 这里换成有权限访问该宜搭应用/表单的用户
        "searchCondition": json.dumps(search_conditions, ensure_ascii=False),
        "pageSize": 100,
        "pageNumber": 1
     }

    try:
        resp = requests.post(PROJECT_INFO_API_URL, headers=headers, data=json.dumps(body))
        resp.raise_for_status()
        payload = resp.json()
        # print(payload)  # 调试时可打开

        # 兼容 data 结构：list 或 {"list": [...], "totalCount": ...}
        raw = payload.get("data")
        if isinstance(raw, dict) and "list" in raw:
            items = raw.get("list", [])
        elif isinstance(raw, list):
            items = raw
        else:
            items = []

        result = []
        for item in items:
            if not isinstance(item, dict):
                continue
            form = item.get("formData") or {}
            if not isinstance(form, dict):
                continue

            # 一般贸易判断（有些字段可能是 *_id，这里两者都兼容）
            trade_type = form.get("textField_ltzg0wn2") or form.get("textField_ltzg0wn2_id")
            if trade_type == "一般贸易":
                result.append(form)

        stock_list = []
        for res in result:
            stock_list.extend(res.get("tableField_lw1uk51m", []))

        # save_path = write_rows_to_excel_no_header(stock_list, out_path="export/采购成本.xlsx")
        # print(f"✅ 写入 Excel：{save_path}")

        return stock_list
        


    except requests.HTTPError as e:
        print(f"❌ HTTP错误：{e}，响应：{getattr(e.response, 'text', '')}")
    except Exception as e:
        print(f"❌ 请求失败：{e}")
    return []


def _to_float(x) -> float:
    try:
        if x is None or x == "":
            return 0.0
        return float(x)
    except Exception:
        return 0.0

def _amount_from(row: Dict[str, Any]) -> float:
    """
    取金额：优先 numberField_lw1hivxm（数值），否则 *_value（字符串）。
    """
    return _to_float(row.get("numberField_lw1hivxm"))

def _currency_code(row: Dict[str, Any]) -> str:
    """
    取币种代码；示例字段是 textField_lw1hivxn（如 'EUR'）。
    如无该字段，回退到常见字段名。
    """
    
    return row.get("textField_lw1hivxn")

def _to_cny(amount: float, code: str, currency: Dict[str, Any]) -> float:
    """
    按 currency 映射换算成人民币。
    约定：currency 的值为“每 100 外币单位兑人民币”（如 USD:717.35, EUR:845.94, JPY:4.9064）。
    """
    if amount <= 0:
        return 0.0
    code = (code or "CNY").upper()
    if code in ("CNY", "RMB", "CNH"):
        return amount
    rate = _to_float(currency.get(code))
    if rate <= 0:
        # 找不到汇率时，保守视为已是 CNY，也可改成跳过
        return amount
    return amount * (rate / 100.0)

def calc_purchase_cost(access_token, month) -> Dict[str, Any]:
    """
    汇总采购“成交总价”：
      - grand_total_cny：全部换算成人民币后的总额
      - by_currency_raw：各币种原币合计
      - by_currency_cny：各币种换算成人民币后的合计
      - count：记录条数
    说明：
      * 成交总价字段：numberField_lw1hivxm（若无则读 numberField_lw1hivxm_value）
      * 币种字段：textField_lw1hivxn（如 EUR/USD/CNY），若无尝试常见字段
      * 汇率映射从 get_currency_list(access_token) 获取，形如 {'USD':717.35, 'EUR':845.94, ...}
    """
    currency = get_currency_list(access_token, month) or {}
    stock_list: List[Dict[str, Any]] = get_purchase_cost(access_token, month) or []

    print("货物明细条数：", len(stock_list))

    by_currency_raw: Dict[str, float] = {}
    by_currency_cny: Dict[str, float] = {}
    grand_total_cny = 0.0

    for stock in stock_list:
        if not isinstance(stock, dict):
            continue
        amt = _amount_from(stock)
        if amt <= 0:
            # 如果你还想兜底尝试“预算价”等别的字段，可在这里追加其它 key
            continue
        ccy = _currency_code(stock)

        by_currency_raw[ccy] = by_currency_raw.get(ccy, 0.0) + amt

        amt_cny = _to_cny(amt, ccy, currency)
        by_currency_cny[ccy] = by_currency_cny.get(ccy, 0.0) + amt_cny
        grand_total_cny += amt_cny

    return {
        "grand_total_cny": round(grand_total_cny, 2),
        "by_currency_raw": {k: round(v, 2) for k, v in by_currency_raw.items()},
        "by_currency_cny": {k: round(v, 2) for k, v in by_currency_cny.items()},
        "count": len(stock_list),
    }