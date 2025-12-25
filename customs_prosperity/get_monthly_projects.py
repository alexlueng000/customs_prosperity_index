# 获取每月26至次月25日的项目信息

import os
import json
import time
import requests
from datetime import datetime
from typing import List, Dict, Any, Union
from zoneinfo import ZoneInfo
from datetime import timezone, timedelta

from customs_prosperity.utils import ts_to_date, last26_to_this25_ms_for

from dotenv import load_dotenv


load_dotenv()

APP_TYPE = "APP_R55Z1QDKMB0VILUQRNJA"            # 宜搭应用ID

PROJECT_INFO_API_URL = "https://api.dingtalk.com/v1.0/yida/forms/instances/advances/query"


def get_monthly_projects(access_token, system_token, form_uuid, month) -> List[str]:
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

    time_range = last26_to_this25_ms_for(month)

    search_conditions = [{
        "key": "dateField_lasgh4io",
        "value": time_range,  # 2025-06-26 00:00:00 ~ 2025-07-25 23:59:59.999, 这个暂时写死，后面需要动态计算
        "type": "DOUBLE",
        "operator": "between",
        "componentName": "DateField"
    }]

    # TODO: 要处理大于100条的情况
    body = {
        "appType": APP_TYPE,             # 固定为 APP（宜搭应用）
        "systemToken": system_token,  # 宜搭 System Token
        "formUuid": form_uuid,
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
        
        # 处理数据：提取 进口代理公司=深圳市深业晋展物料供应有限公司 的合同编号
        contract_ids = []
        for instance in data.get("data", []):
            form_data = instance.get("formData", {})
            company = form_data.get("selectField_l7pslvo9")  # 进口代理公司字段
            if company == "深圳市深业晋展物料供应有限公司":
                contract_id = form_data.get("textField_ky9zhf07")  # 合同编号字段
                sign_time = form_data.get("dateField_lasgh4io")  # 合同签署日期字段
                sign_time_str = ts_to_date(sign_time)
                if contract_id:
                    contract_ids.append({"contract_id": contract_id, "sign_time": sign_time, "sign_time_str": sign_time_str})

        print("✅ 成功获取{}条数据！".format(len(contract_ids)))
        print(contract_ids)
        return contract_ids

    except requests.HTTPError as e:
        print(f"❌ HTTP错误：{e}，响应：{getattr(e.response, 'text', '')}")
    except Exception as e:
        print(f"❌ 请求失败：{e}")
    return []