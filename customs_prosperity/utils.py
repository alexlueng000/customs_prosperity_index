import os
import json
import requests
import time
from datetime import datetime, date, timedelta, timezone
from typing import List, Dict, Any, Union
import calendar

from dotenv import load_dotenv

try:
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
except Exception:
    ZoneInfo = None
    class ZoneInfoNotFoundError(Exception): pass


load_dotenv()

CURRENCY_APP_TYPE = "APP_B3VRT03OG5ENDV602L8P"            # 宜搭应用ID
CURRENCY_FORM_CODE = "FORM-KW766OD1CBO5J33LE0M0C5UF7SZG3L0IW7DBL52"
CURRENCY_SYSTEM_TOKEN = "JO8668C1JKQ58DZEC51AJ6PABHBM2N0ROD3BLQD"

PROJECT_INFO_API_URL = "https://api.dingtalk.com/v1.0/yida/forms/instances/advances/query"

# 中文/别名 -> ISO 4217 代码
CURRENCY_MAP = {
    "人民币": "CNY", "RMB": "CNY", "CNY": "CNY",
    "美元": "USD", "USD": "USD",
    "欧元": "EUR", "EUR": "EUR",
    "英镑": "GBP", "GBP": "GBP",
    "日元": "JPY", "JPY": "JPY",
    "港币": "HKD", "港元": "HKD", "HKD": "HKD",
    "瑞士法郎": "CHF", "瑞郎": "CHF", "CHF": "CHF",
    "加元": "CAD", "CAD": "CAD",
    "澳元": "AUD", "澳大利亚元": "AUD", "AUD": "AUD",
    "新台币": "TWD", "台币": "TWD", "新台幣": "TWD", "TWD": "TWD",
    "韩元": "KRW", "韓元": "KRW", "KRW": "KRW",
    "新加坡元": "SGD", "坡币": "SGD", "新元": "SGD", "SGD": "SGD",
    "泰铢": "THB", "THB": "THB",
    "越南盾": "VND", "VND": "VND",
    "印度卢比": "INR", "INR": "INR",
}

def _parse_iso(dt_str: str) -> datetime:
    try:
        return datetime.fromisoformat(dt_str.replace("Z", "+00:00"))
    except Exception:
        return datetime.min.replace(tzinfo=timezone.utc)

def _to_iso_code(label: str) -> str:
    """把币种中文/别名映射为 ISO 代码；未识别则尽量返回三字母大写，否则原样"""
    if label is None:
        return ""
    s = "".join(str(label).split())  # 去掉各种空白（含中文空格）
    # 先查映射（原样 & 大写）
    if s in CURRENCY_MAP:
        return CURRENCY_MAP[s]
    if s.upper() in CURRENCY_MAP:
        return CURRENCY_MAP[s.upper()]
    # 若本身就是三字母
    su = s.upper()
    if len(su) == 3 and su.isalpha():
        return su
    return s  # 兜底：保留原文本，避免丢数据

def extract_currency_rates_iso(payload):
    """
    提取 {ISO币种: 汇率}；同一币种多条，取 modifiedTimeGMT 最新的一条。
    汇率优先 numberField_lbd7wr7m（数值），否则解析 numberField_lbd7wr7m_value（字符串）
    """
    raw = payload.get("data")
    if isinstance(raw, dict) and "list" in raw:
        items = raw.get("list", [])
    elif isinstance(raw, list):
        items = raw
    else:
        items = []

    latest = {}  # {iso: (dt, rate_float)}

    for item in items:
        form = (item or {}).get("formData", {}) or {}
        ccy_label = form.get("textField_lbd7wr7l")
        iso = _to_iso_code(ccy_label)
        if not iso:
            continue

        rate = form.get("numberField_lbd7wr7m")
        if rate is None:
            v = form.get("numberField_lbd7wr7m_value")
            if v is not None:
                try:
                    rate = float(v)
                except Exception:
                    rate = None
        if rate is None:
            continue

        ts = item.get("modifiedTimeGMT") or item.get("createTimeGMT") or ""
        dt = _parse_iso(ts) if ts else datetime.min.replace(tzinfo=timezone.utc)

        prev = latest.get(iso)
        if (prev is None) or (dt > prev[0]):
            latest[iso] = (dt, float(rate))

    return {iso: rate for iso, (_, rate) in latest.items()}

def day_ts_ms(day, tz: str = "Asia/Shanghai", closed_interval: bool = False):
    """
    计算某一天在指定时区的 [开始毫秒, 结束毫秒]。
    - day: "YYYY-MM-DD" | datetime.date | datetime.datetime
    - tz: 时区，默认 Asia/Shanghai
    - closed_interval=False: 返回 [当日00:00:00.000, 次日00:00:00.000)  —— 上闭下开
      closed_interval=True : 返回 [当日00:00:00.000, 当日23:59:59.999] —— 闭区间
    返回: (start_ms, end_ms)  都是 int（毫秒）
    """
    # 解析输入日期
    if isinstance(day, str):
        d = date.fromisoformat(day)  # "YYYY-MM-DD"
    elif isinstance(day, datetime):
        d = day.date()
    elif isinstance(day, date):
        d = day
    else:
        raise ValueError("day 需为 'YYYY-MM-DD' 字符串、date 或 datetime")

    tzinfo = ZoneInfo(tz)
    start = datetime(d.year, d.month, d.day, 0, 0, 0, tzinfo=tzinfo)

    if closed_interval:
        # 当日 23:59:59.999
        end = start + timedelta(days=1) - timedelta(milliseconds=1)
    else:
        # 次日 00:00:00.000（上闭下开，推荐用于区间查询）
        end = start + timedelta(days=1)

    start_ms = int(start.timestamp() * 1000)
    end_ms = int(end.timestamp() * 1000)
    return start_ms, end_ms

def day_ts_ms_for_month(month_str: str, day: int = 24,
                        tz: str = "Asia/Shanghai",
                        closed_interval: bool = False):
    """
    计算给定月份(yyyy-mm)里第 day 天的时间戳区间：
      - closed_interval=False: [当天00:00:00.000, 次日00:00:00.000)  上闭下开（推荐）
      - closed_interval=True : [当天00:00:00.000, 当天23:59:59.999] 闭区间
    返回: (start_ms, end_ms)
    依赖：已有的 day_ts_ms()
    """
    s = month_str.strip()
    try:
        y_str, m_str = s.split("-", 1)
        y, m = int(y_str), int(m_str)
        if not (1 <= m <= 12):
            raise ValueError
    except Exception:
        raise ValueError("month_str 必须是 'yyyy-mm' 形式，例如 '2025-08'")

    # 校验当月是否有该日
    last_day = calendar.monthrange(y, m)[1]
    if not (1 <= day <= last_day):
        raise ValueError(f"{month_str} 没有第 {day} 天（该月天数为 {last_day}）")

    target = date(y, m, day)
    return day_ts_ms(target, tz=tz, closed_interval=closed_interval)

# 取每个24号的原币汇率
def get_currency_list(access_token, month):


    headers = {
        "x-acs-dingtalk-access-token": access_token,
        "Content-Type": "application/json"
    }

    start_ts, end_ts = day_ts_ms_for_month(month)

    search_conditions = [{
        "key": "dateField_lbeoybjd",
        "value": [start_ts, end_ts], # 介于7.24 和 7.26 之间的数据
        "type": "DOUBLE",
        "operator": "between",
        "componentName": "DateField"
    }]

    body = {
        "appType": CURRENCY_APP_TYPE,             # 固定为 APP（宜搭应用）
        "systemToken": CURRENCY_SYSTEM_TOKEN,  # 宜搭 System Token
        "formUuid": CURRENCY_FORM_CODE,
        "dataCreateFrom": 0,          # 可选：0=全部；1=我创建；2=我参与
        "userId": "571848422",           # 这里换成有权限访问该宜搭应用/表单的用户
        "searchCondition": json.dumps(search_conditions, ensure_ascii=False),
        "pageSize": 100,
        "pageNumber": 1
     }

    try:
        resp = requests.post(PROJECT_INFO_API_URL, headers=headers, data=json.dumps(body))
        resp.raise_for_status()
        data = resp.json()
        result = extract_currency_rates_iso(data)
        # print(result)
        return result

    except requests.HTTPError as e:
        print(f"❌ HTTP错误：{e}，响应：{getattr(e.response, 'text', '')}")
    except Exception as e:
        print(f"❌ 请求失败：{e}")
    return []



def _get_tz(tz_str: str):
    """优先 ZoneInfo；失败则用常见时区兜底（Windows 无 tzdata 时也能用）。"""
    if ZoneInfo is not None:
        try:
            return ZoneInfo(tz_str)
        except Exception:
            pass
    # 常用兜底
    if tz_str == "Asia/Shanghai":
        return timezone(timedelta(hours=8))
    if tz_str.upper() in ("UTC", "Etc/UTC"):
        return timezone.utc
    raise ZoneInfoNotFoundError(
        f"No time zone found for {tz_str}. 建议: pip install tzdata"
    )

def ts_to_str(ts, tz: str = "Asia/Shanghai", fmt: str = "%Y-%m-%d %H:%M:%S") -> str:
    """
    将 Unix 时间戳(秒或毫秒)转为指定时区的格式化字符串。
    - ts: int/float/str，支持 10 位(秒) 或 13 位(毫秒)
    - tz: IANA 时区名，默认 Asia/Shanghai
    - fmt: 时间格式，默认 '%Y-%m-%d %H:%M:%S'
    """
    t = float(ts)
    if t > 1e12:   # 毫秒时间戳
        t /= 1000.0
    return datetime.fromtimestamp(t, tz=_get_tz(tz)).strftime(fmt)

def ts_to_date(ts, tz: str = "Asia/Shanghai") -> str:
    """仅返回日期(YYYY-MM-DD)。"""
    return ts_to_str(ts, tz, "%Y-%m-%d")


def now_ts_ms() -> int:
    """当前时间 → Unix 毫秒时间戳（不依赖时区库）。"""
    return int(time.time() * 1000)

def now_ts_ms_tz(tz: str = "Asia/Shanghai") -> int:
    """当前时间（指定时区）→ Unix 毫秒时间戳。"""
    return int(datetime.now(_get_tz(tz)).timestamp() * 1000)

# 返回指定日期的 Unix 毫秒时间戳
def now_ts_ms_tz_month(tz: str = "Asia/Shanghai", date: str = "2025-08-01") -> int:
    """返回指定日期的 Unix 毫秒时间戳"""
    return int(datetime.fromisoformat(date).timestamp() * 1000)


def last26_to_this25_ms_for(month_str: str, tz: str = "Asia/Shanghai", inclusive_end: bool = True):
    """
    计算给定月份（格式 'yyyy-mm'）的区间：
      start: 上个月26号 00:00:00
      end  : 本月25号 23:59:59.999（inclusive_end=True）
             或 本月26号 00:00:00（inclusive_end=False，上闭下开）
    返回 (start_ms, end_ms) —— 毫秒时间戳
    """
    s = month_str.strip()
    try:
        y_str, m_str = s.split("-", 1)
        y, m = int(y_str), int(m_str)
        if not (1 <= m <= 12):
            raise ValueError
    except Exception:
        raise ValueError("month_str 需为 'yyyy-mm'，例如 '2025-08'")

    tzinfo = _get_tz(tz)

    # 计算上个月
    if m == 1:
        py, pm = y - 1, 12
    else:
        py, pm = y, m - 1

    start = datetime(py, pm, 26, 0, 0, 0, tzinfo=tzinfo)
    if inclusive_end:
        end = datetime(y, m, 25, 23, 59, 59, 999000, tzinfo=tzinfo)
    else:
        end = datetime(y, m, 26, 0, 0, 0, tzinfo=tzinfo)

    return int(start.timestamp() * 1000), int(end.timestamp() * 1000)
