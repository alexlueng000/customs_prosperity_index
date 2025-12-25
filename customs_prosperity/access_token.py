import os
import json
import time 

import requests 


ACCESS_TOKEN_URL = "https://api.dingtalk.com/v1.0/oauth2/accessToken"
TOKEN_FILE = "dingtalk_token.json"

DINKTALK_APP_KEY = "dingzuwhfohmlvdsdzwm"          # 你的宜搭应用的 AppKey
CLIENT_SECRET = "4xzWH3nnJM8hlHOITFwgmKH64nGs64-LPazZVpxdBJ_5FGPAsK9z_H0Lvt310RAx"



def get_dingtalk_access_token() -> str:
    # 尝试读取已有 token
    if os.path.exists(TOKEN_FILE):
        with open(TOKEN_FILE, "r") as f:
            data = json.load(f)
            if time.time() < data.get("expires_at", 0):
                print("✅ 使用缓存的 accessToken")
                return data["access_token"]

    # 缓存不存在或已过期，重新获取
    headers = {
        "Content-Type": "application/json"
    }
    payload = {
        "appKey": DINKTALK_APP_KEY,
        "appSecret": CLIENT_SECRET
    }

    try:
        response = requests.post(ACCESS_TOKEN_URL, json=payload, headers=headers)
        response.raise_for_status()
        res_data = response.json()
        access_token = res_data.get("accessToken")
        expire_in = res_data.get("expireIn", 7200)  # 默认 2 小时

        if access_token:
            print("✅ 成功获取新的 accessToken")
            with open(TOKEN_FILE, "w") as f:
                json.dump({
                    "access_token": access_token,
                    "expires_at": time.time() + expire_in - 60  # 提前 1 分钟过期
                }, f)
            return access_token
        else:
            print("⚠️ 获取失败，响应内容：", res_data)
            return None
    except requests.exceptions.RequestException as e:
        print("❌ 请求失败：", e)
        return None