import os
import json
import time
import requests
from datetime import datetime
from typing import List, Dict, Any, Union

from dotenv import load_dotenv


"""
流程：
1. 获取每月26至次月25日的项目信息
2. 根据项目信息获取合同信息
3. 根据合同信息获取货物明细
4. 计算各自需要的金额
5. 与上月数据进行比较
6. 结果写回宜搭

"""


# === 1. 配置你的信息 ===
DINKTALK_APP_KEY = "dingzuwhfohmlvdsdzwm"          # 你的宜搭应用的 AppKey
CLIENT_SECRET = "4xzWH3nnJM8hlHOITFwgmKH64nGs64-LPazZVpxdBJ_5FGPAsK9z_H0Lvt310RAx"
DINKTALK_APP_SECRET = "6Q866L81UPU4TY6NBOTYZBB28OUC3K1N7EM9LG91"    # 你的宜搭应用的 AppSecret
APP_TYPE = "APP_R55Z1QDKMB0VILUQRNJA"            # 宜搭应用ID
PROJECT_INFO_FORM_CODE = "FORM-TP866D91MJO5MFN08AMJGA8H52ZV3HPX6XRALD1"      # 你要查询的表单的 "编码" (在表单设置里找)
ORG_ID = "ding92dcc27e50e36d1a"           # 你的企业 corpId

# API 地址
ACCESS_TOKEN_URL = "https://api.dingtalk.com/v1.0/oauth2/accessToken"


BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
TOKEN_FILE = os.path.join(BASE_DIR, "dingtalk_token.json")
RESULT_FILE = os.path.join(BASE_DIR, "project_information.json")


load_dotenv()

# === 2. 获取 access_token ===
# 宜搭get access token


PROJECT_INFO_API_URL = "https://api.dingtalk.com/v1.0/yida/forms/instances/advances/query"

search_conditions = [{
    "key": "dateField_lasgh4io",
    "value": [1750867200000, 1753459199999],  # 2025-06-26 00:00:00 ~ 2025-07-25 23:59:59.999
    "type": "DOUBLE",
    "operator": "between",
    "componentName": "DateField",
    "page": 1,
    "pageSize": 100
}]

def get_first_page_instances(access_token, system_token, form_uuid, user_id, user_id_type="userId"):
    """
    access_token: x-acs-dingtalk-access-token
    system_token: 宜搭应用的 System Token（不是钉钉 appSecret）
    form_uuid:    FORM-xxxxx（宜搭表单UUID）
    user_id:      调用人ID（按 user_id_type 指定类型）
    user_id_type: "userId" | "openId" | "unionId"
    """
    headers = {
        "x-acs-dingtalk-access-token": access_token,
        "Content-Type": "application/json"
    }

    body = {
        "appType": APP_TYPE,             # 固定为 APP（宜搭应用）
        "systemToken": system_token,  # 宜搭 System Token
        "formUuid": form_uuid,
        # "pageSize": 20,
        # "pageNumber": 1,
        "dataCreateFrom": 0,          # 可选：0=全部；1=我创建；2=我参与
        # 如果需要根据字段筛选，可传 searchFieldJson（字符串）
        # "searchFieldJson": json.dumps({"项目名称": "xxx"}, ensure_ascii=False),
        "userId": "571848422",           # 这里换成有权限访问该宜搭应用/表单的用户
        "searchCondition": json.dumps(search_conditions, ensure_ascii=False),
        "pageSize": 100,
        "pageNumber": 1
     }

    try:
        resp = requests.post(PROJECT_INFO_API_URL, headers=headers, data=json.dumps(body))
        # resp.raise_for_status()
        data = resp.json()
        print(data)

        if data["data"]:
            instances = data["data"]
            total = len(instances)
            print(f"✅ 成功获取数据！共 {total} 条，本次返回 {len(instances)} 条。")


            # === 写入 JSON 文件 ===
            with open(RESULT_FILE, "w", encoding="utf-8") as f:
                json.dump(instances, f, ensure_ascii=False, indent=4)
            print(f"💾 数据已保存到 {RESULT_FILE}")
        else:
            print(f"❌ API 返回异常：{data}")

    except requests.HTTPError as e:
        print(f"❌ HTTP错误：{e}，响应：{getattr(e.response, 'text', '')}")
    except Exception as e:
        print(f"❌ 请求失败：{e}")


def extract_field_values_from_file(
    json_path: str,
    field_key: str = "textField_l7psgjt7",
    keep_empty: bool = False
) -> List[Dict[str, Any]]:
    """
    从 project_information.json 中提取指定字段的值（默认 textField_l7psgjt7）。
    兼容:
      - instance["formData"] 为 dict
      - instance["formDatas"] 为 list[dict]
    返回: [{"instanceId": "...", "value": ...}, ...]
    """
    with open(json_path, "r", encoding="utf-8") as f:
        data: Union[List[Any], Dict[str, Any]] = json.load(f)

    # 允许文件里是 list 或 {"result":{"data":[...]}} 结构
    if isinstance(data, dict):
        instances = data.get("result", {}).get("data") or data.get("data") or []
    else:
        instances = data

    def _normalize_value(v: Any) -> Any:
        # 如果值是复杂结构，转成 JSON 字符串，避免不可序列化或打印异常
        if isinstance(v, (dict, list)):
            return json.dumps(v, ensure_ascii=False)
        return v

    results: List[Dict[str, Any]] = []
    seen_ids = set()

    for inst in instances or []:
        iid = inst.get("instanceId") or inst.get("id") or ""
        if iid in seen_ids:
            continue
        seen_ids.add(iid)

        value = None

        # 情况1：formData 为 dict，常见键用 field_key 直接取
        form_data = inst.get("formData")
        if isinstance(form_data, dict) and field_key in form_data:
            raw = form_data.get(field_key)
            # 有些返回里会是 {"value": "..."}，做下兜底
            if isinstance(raw, dict) and "value" in raw:
                value = raw.get("value")
            else:
                value = raw

        # 情况2：formDatas 为数组，每项可能包含 key/name/bizAlias 其一与字段匹配
        if value is None:
            form_datas = inst.get("formDatas")
            if isinstance(form_datas, list):
                for item in form_datas:
                    key_hit = (
                        item.get("key") == field_key
                        or item.get("name") == field_key
                        or item.get("bizAlias") == field_key
                    )
                    if key_hit:
                        # 常见候选位：value / text / content / label
                        value = (
                            item.get("value")
                            if item.get("value") not in (None, "")
                            else item.get("text")
                            or item.get("content")
                            or item.get("label")
                        )
                        break

        # 过滤空值（可选）
        if value in (None, "") and not keep_empty:
            continue

        results.append({
            "instanceId": iid,
            "value": _normalize_value(value)
        })

    return results


CONTRACT_DETAIL_FORM_CODE = "FORM-HT866U91JVN4V3LWAWXX5AYC8UG63K2N7EM9LQZ5"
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
        # "pageSize": 20,
        # "pageNumber": 1,
        "dataCreateFrom": 0,          # 可选：0=全部；1=我创建；2=我参与
        # 如果需要根据字段筛选，可传 searchFieldJson（字符串）
        # "searchFieldJson": json.dumps({"项目名称": "xxx"}, ensure_ascii=False),
        "userId": "571848422",           # 这里换成有权限访问该宜搭应用/表单的用户
        "searchCondition": json.dumps(contract_search_conditions, ensure_ascii=False),
     }

    try:
        resp = requests.post(CONTRACT_DETAIL_API_URL, headers=headers, data=json.dumps(body))
        # resp.raise_for_status()
        data = resp.json()
        print(data)



    except requests.HTTPError as e:
        print(f"❌ HTTP错误：{e}，响应：{getattr(e.response, 'text', '')}")
    except Exception as e:
        print(f"❌ 请求失败：{e}")


# === 主程序 ===
if __name__ == "__main__":
    # print("BASE_DIR: ", BASE_DIR)
    # print("🚀 开始获取宜搭表单数据 (v2.0 API)...")
    
    token = get_dingtalk_access_token()
    if not token:
        exit(1)
    
    # get_first_page_instances(access_token=token, system_token=DINKTALK_APP_SECRET, form_uuid=PROJECT_INFO_FORM_CODE, user_id=571848422)
    # # print(json.dumps(search_conditions))
    # print("🎉 获取成功！")
    get_project_info_by_contract_id("24JZBTPB09-417", token, DINKTALK_APP_SECRET, CONTRACT_DETAIL_FORM_CODE)