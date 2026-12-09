# -*- coding: utf-8 -*-

"""
Author: Hmily
GitHub: https://github.com/ihmily
Date: 2023-09-03 19:18:36
Update: 2025-01-23 17:16:12
Copyright (c) 2023-2024 by Hmily, All Rights Reserved.
"""
from typing import Dict, Any
import json
import re
import base64
import hmac
import hashlib
import time
import urllib.request
import urllib.error
import sys
from pathlib import Path
import smtplib
from email.header import Header
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

no_proxy_handler = urllib.request.ProxyHandler({})
opener = urllib.request.build_opener(no_proxy_handler)
headers: Dict[str, str] = {'Content-Type': 'application/json'}

_MONITOR_SUITE_ROOT = Path(__file__).resolve().parents[2]
if str(_MONITOR_SUITE_ROOT) not in sys.path:
    sys.path.insert(0, str(_MONITOR_SUITE_ROOT))
from shared.robin_relay import notify_robin_async


def dingtalk(url: str, content: str, number: str = None, is_atall: bool = False) -> Dict[str, Any]:
    success = []
    error = []
    api_list = url.replace('，', ',').split(',') if url.strip() else []
    for api in api_list:
        json_data = {
            'msgtype': 'text',
            'text': {
                'content': content,
            },
            "at": {
                "atMobiles": [
                    number
                ],
                "isAtAll": is_atall
            },
        }
        try:
            data = json.dumps(json_data).encode('utf-8')
            req = urllib.request.Request(api, data=data, headers=headers)
            response = opener.open(req, timeout=10)
            json_str = response.read().decode('utf-8')
            json_data = json.loads(json_str)
            if json_data['errcode'] == 0:
                success.append(api)
            else:
                error.append(api)
                print(f'钉钉推送失败, 推送地址：{api}, {json_data["errmsg"]}')
        except Exception as e:
            error.append(api)
            print(f'钉钉推送失败, 推送地址：{api}, 错误信息:{e}')
    return {"success": success, "error": error}


def xizhi(url: str, title: str, content: str) -> Dict[str, Any]:
    success = []
    error = []
    api_list = url.replace('，', ',').split(',') if url.strip() else []
    for api in api_list:
        json_data = {
            'title': title,
            'content': content
        }
        try:
            data = json.dumps(json_data).encode('utf-8')
            req = urllib.request.Request(api, data=data, headers=headers)
            response = opener.open(req, timeout=10)
            json_str = response.read().decode('utf-8')
            json_data = json.loads(json_str)
            if json_data['code'] == 200:
                success.append(api)
            else:
                error.append(api)
                print(f'微信推送失败, 推送地址：{api}, 失败信息：{json_data["msg"]}')
        except Exception as e:
            error.append(api)
            print(f'微信推送失败, 推送地址：{api}, 错误信息:{e}')
    return {"success": success, "error": error}


def send_email(email_host: str, login_email: str, email_pass: str, sender_email: str, sender_name: str,
               to_email: str, title: str, content: str, smtp_port: str = None, open_ssl: bool = True) -> Dict[str, Any]:
    receivers = to_email.replace('，', ',').split(',') if to_email.strip() else []

    try:
        message = MIMEMultipart()
        send_name = base64.b64encode(sender_name.encode("utf-8")).decode()
        message['From'] = f'=?UTF-8?B?{send_name}?= <{sender_email}>'
        message['Subject'] = Header(title, 'utf-8')
        if len(receivers) == 1:
            message['To'] = receivers[0]

        t_apart = MIMEText(content, 'plain', 'utf-8')
        message.attach(t_apart)

        if open_ssl:
            smtp_port = int(smtp_port) or 465
            smtp_obj = smtplib.SMTP_SSL(email_host, smtp_port)
        else:
            smtp_port = int(smtp_port) or 25
            smtp_obj = smtplib.SMTP(email_host, smtp_port)
        smtp_obj.login(login_email, email_pass)
        smtp_obj.sendmail(sender_email, receivers, message.as_string())
        return {"success": receivers, "error": []}
    except smtplib.SMTPException as e:
        print(f'邮件推送失败, 推送邮箱：{to_email}, 错误信息:{e}')
        return {"success": [], "error": receivers}


def tg_bot(chat_id: int, token: str, content: str) -> Dict[str, Any]:
    try:
        json_data = {
            "chat_id": chat_id,
            'text': content
        }
        url = f'https://api.telegram.org/bot{token}/sendMessage'
        data = json.dumps(json_data).encode('utf-8')
        req = urllib.request.Request(url, data=data, headers=headers)
        response = urllib.request.urlopen(req, timeout=15)
        json_str = response.read().decode('utf-8')
        _json_data = json.loads(json_str)
        return {"success": [1], "error": []}
    except Exception as e:
        print(f'tg推送失败, 聊天ID：{chat_id}, 错误信息:{e}')
        return {"success": [], "error": [1]}


def bark(api: str, title: str = "message", content: str = 'test', level: str = "active",
         badge: int = 1, auto_copy: int = 1, sound: str = "", icon: str = "", group: str = "",
         is_archive: int = 1, url: str = "") -> Dict[str, Any]:
    success = []
    error = []
    api_list = api.replace('，', ',').split(',') if api.strip() else []
    for _api in api_list:
        json_data = {
            "title": title,
            "body": content,
            "level": level,
            "badge": badge,
            "autoCopy": auto_copy,
            "sound": sound,
            "icon": icon,
            "group": group,
            "isArchive": is_archive,
            "url": url
        }
        try:
            data = json.dumps(json_data).encode('utf-8')
            req = urllib.request.Request(_api, data=data, headers=headers)
            response = opener.open(req, timeout=10)
            json_str = response.read().decode("utf-8")
            json_data = json.loads(json_str)
            if json_data['code'] == 200:
                success.append(_api)
            else:
                error.append(_api)
                print(f'Bark推送失败, 推送地址：{_api}, 失败信息：{json_data["message"]}')
        except Exception as e:
            error.append(api)
            print(f'Bark推送失败, 推送地址：{_api}, 错误信息:{e}')
    return {"success": success, "error": error}


def ntfy(api: str, title: str = "message", content: str = 'test', tags: str = 'tada', priority: int = 3,
         action_url: str = "", attach: str = "", filename: str = "", click: str = "", icon: str = "",
         delay: str = "", email: str = "", call: str = "") -> Dict[str, Any]:
    success = []
    error = []
    api_list = api.replace('，', ',').split(',') if api.strip() else []
    tags = tags.replace('，', ',').split(',') if tags else ['partying_face']
    actions = [{"action": "view", "label": "view live", "url": action_url}] if action_url else []
    for _api in api_list:
        server, topic = _api.rsplit('/', maxsplit=1)
        json_data = {
            "topic": topic,
            "title": title,
            "message": content,
            "tags": tags,
            "priority": priority,
            "attach": attach,
            "filename": filename,
            "click": click,
            "actions": actions,
            "markdown": False,
            "icon": icon,
            "delay": delay,
            "email": email,
            "call": call
        }

        try:
            data = json.dumps(json_data, ensure_ascii=False).encode('utf-8')
            req = urllib.request.Request(server, data=data, headers=headers)
            response = opener.open(req, timeout=10)
            json_str = response.read().decode("utf-8")
            json_data = json.loads(json_str)
            if "error" not in json_data:
                success.append(_api)
            else:
                error.append(_api)
                print(f'ntfy推送失败, 推送地址：{_api}, 失败信息：{json_data["error"]}')
        except urllib.error.HTTPError as e:
            error.append(_api)
            error_msg = e.read().decode("utf-8")
            print(f'ntfy推送失败, 推送地址：{_api}, 错误信息:{json.loads(error_msg)["error"]}')
        except Exception as e:
            error.append(api)
            print(f'ntfy推送失败, 推送地址：{_api}, 错误信息:{e}')
    return {"success": success, "error": error}


def pushplus(token: str, title: str, content: str) -> Dict[str, Any]:
    """
    PushPlus推送通知
    API文档: https://www.pushplus.plus/doc/
    """
    success = []
    error = []
    token_list = token.replace('，', ',').split(',') if token.strip() else []
    
    for _token in token_list:
        json_data = {
            'token': _token,
            'title': title,
            'content': content
        }
        
        try:
            url = 'https://www.pushplus.plus/send'
            data = json.dumps(json_data).encode('utf-8')
            req = urllib.request.Request(url, data=data, headers=headers)
            response = opener.open(req, timeout=10)
            json_str = response.read().decode('utf-8')
            json_data = json.loads(json_str)
            
            if json_data.get('code') == 200:
                success.append(_token)
            else:
                error.append(_token)
                print(f'PushPlus推送失败, Token：{_token}, 失败信息：{json_data.get("msg", "未知错误")}')
        except Exception as e:
            error.append(_token)
            print(f'PushPlus推送失败, Token：{_token}, 错误信息:{e}')
    
    return {"success": success, "error": error}


def feishu(webhook_url: str, title: str, content: str, webhook_secret: str = "",
           app_id: str = "", app_secret: str = "", chat_id: str = "",
           mention_open_ids="", *, publish_robin: bool = True) -> Dict[str, Any]:
    """
    飞书机器人推送通知（支持Webhook和应用两种模式）
    Webhook文档: https://open.feishu.cn/document/client-docs/bot-v3/add-custom-bot
    应用文档: https://open.feishu.cn/document/server-docs/im-v1/message/create

    卡片风格与B站监控对齐：红色标题条 + lark_md 正文 + 可选「立即进入房间」按钮（
    从正文 [打开直播间](url) 标记提取）。配了 open_id 时额外 @人 + 加急强提醒。
    """
    success = []
    error = []
    if publish_robin:
        notify_robin_async(title, content, "douyin-live")

    # 解析 @提醒 open_id（列表或逗号/空格分隔的字符串）
    if isinstance(mention_open_ids, (list, tuple)):
        mention_list = [str(x).strip() for x in mention_open_ids if str(x).strip()]
    else:
        mention_list = [x.strip() for x in re.split(r'[，,\s]+', str(mention_open_ids or '')) if x.strip()]

    # 从正文提取直播间链接 [打开直播间](url) -> 生成「立即进入房间」按钮
    url_match = re.search(r'\[打开直播间\]\((https?://[^)]+)\)', content)
    room_url = url_match.group(1) if url_match else None

    mention_prefix = "".join(f"<at id={oid}></at> " for oid in mention_list)
    elements = [{"tag": "div", "text": {"tag": "lark_md", "content": (mention_prefix + content)[:3500]}}]
    if room_url:
        elements.append({"tag": "action", "actions": [
            {"tag": "button", "text": {"tag": "plain_text", "content": "立即进入房间"},
             "type": "primary", "url": room_url}
        ]})
    header = {"template": "red", "title": {"tag": "plain_text", "content": title[:100]}}
    card = {"config": {"wide_screen_mode": True}, "header": header, "elements": elements}

    # 优先使用webhook模式，其次使用应用模式
    if webhook_url.strip():
        webhook_list = webhook_url.replace('，', ',').split(',')
        for index, url in enumerate(webhook_list, 1):
            try:
                payload = {"msg_type": "interactive", "card": card}

                if webhook_secret:
                    timestamp = str(int(time.time()))
                    string_to_sign = f"{timestamp}\n{webhook_secret}"
                    hmac_code = hmac.new(
                        string_to_sign.encode("utf-8"),
                        b"",
                        digestmod=hashlib.sha256,
                    ).digest()
                    sign = base64.b64encode(hmac_code).decode("utf-8")
                    payload["timestamp"] = timestamp
                    payload["sign"] = sign

                data = json.dumps(payload, ensure_ascii=False).encode('utf-8')
                req = urllib.request.Request(url, data=data, headers=headers)
                response = opener.open(req, timeout=10)
                json_str = response.read().decode('utf-8')
                json_data = json.loads(json_str)

                if json_data.get('code') == 0 or json_data.get('StatusCode') == 0:
                    success.append(url)
                else:
                    error.append(url)
                    code = json_data.get('code', json_data.get('StatusCode'))
                    code = code if isinstance(code, int) else 'unknown'
                    print(f'飞书推送失败，Webhook 目标 #{index}，平台返回码：{code}')
            except Exception as e:
                error.append(url)
                print(f'飞书推送失败，Webhook 目标 #{index}，错误类型：{type(e).__name__}')

    elif app_id.strip() and app_secret.strip() and chat_id.strip():
        # 应用模式：先获取token，再发送消息
        try:
            # 获取tenant_access_token
            token_url = "https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal"
            token_payload = json.dumps({"app_id": app_id, "app_secret": app_secret}).encode('utf-8')
            token_req = urllib.request.Request(token_url, data=token_payload, headers=headers)
            token_resp = opener.open(token_req, timeout=10)
            token_data = json.loads(token_resp.read().decode('utf-8'))

            if token_data.get('code') != 0:
                print(f'飞书获取token失败: {token_data}')
                return {"success": [], "error": [app_id]}

            access_token = token_data['tenant_access_token']

            # 发送消息
            msg_url = "https://open.feishu.cn/open-apis/im/v1/messages?receive_id_type=chat_id"
            msg_payload = json.dumps({
                "receive_id": chat_id,
                "msg_type": "interactive",
                "content": json.dumps(card, ensure_ascii=False)
            }, ensure_ascii=False).encode('utf-8')

            msg_req = urllib.request.Request(
                msg_url,
                data=msg_payload,
                headers={
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {access_token}"
                }
            )
            msg_resp = opener.open(msg_req, timeout=10)
            msg_data = json.loads(msg_resp.read().decode('utf-8'))

            if msg_data.get('code') == 0:
                success.append(chat_id)
                # 配了 open_id 则发加急(强提醒)，让消息在手机上弹窗提醒（与B站监控一致）
                if mention_list:
                    message_id = (msg_data.get('data') or {}).get('message_id')
                    if message_id:
                        try:
                            urgent_url = (f"https://open.feishu.cn/open-apis/im/v1/messages/{message_id}"
                                          f"/urgent_app?user_id_type=open_id")
                            urgent_req = urllib.request.Request(
                                urgent_url,
                                data=json.dumps({"user_id_list": mention_list}).encode('utf-8'),
                                headers={"Content-Type": "application/json",
                                         "Authorization": f"Bearer {access_token}"},
                                method="PATCH",
                            )
                            opener.open(urgent_req, timeout=10)
                        except Exception as e:
                            print(f'飞书加急失败(不影响消息发送): {e}')
            else:
                error.append(chat_id)
                print(f'飞书推送失败, ChatID：{chat_id}, 失败信息：{msg_data.get("msg")}')
        except Exception as e:
            error.append(chat_id)
            print(f'飞书推送失败, 错误信息:{e}')
    else:
        print('飞书推送未配置，请配置Webhook地址或应用AppID/AppSecret/ChatID')

    return {"success": success, "error": error}


if __name__ == '__main__':
    send_title = '直播通知'  # 标题
    send_content = '张三 开播了！'  # 推送内容

    # 钉钉推送通知
    webhook_api = ''  # 替换成自己Webhook链接,参考文档：https://open.dingtalk.com/document/robots/custom-robot-access
    phone_number = ''  # 被@用户的手机号码
    is_atall = ''  # 是否@全体
    # dingtalk(webhook_api, send_content, phone_number)

    # 微信推送通知
    # 替换成自己的单点推送接口,获取地址：https://xz.qqoq.net/#/admin/one
    # 当然也可以使用其他平台API 如server酱 使用方法一样
    xizhi_api = 'https://xizhi.qqoq.net/xxxxxxxxx.send'
    # xizhi(xizhi_api, send_content)

    # telegram推送通知
    tg_token = ''  # tg搜索"BotFather"获取的token值
    tg_chat_id = 000000  # tg搜索"userinfobot"获取的chat_id值，即可发送推送消息给你自己，如果下面的是群组id则发送到群
    # tg_bot(tg_chat_id, tg_token, send_content)

    # email_message(
    #     email_host="smtp.qq.com",
    #     login_email="",
    #     email_pass="",
    #     sender_email="",
    #     sender_name="",
    #     to_email="",
    #     title="",
    #     content="",
    # )

    bark_url = 'https://xxx.xxx.com/key/'
    # bark(bark_url, send_title, send_content)

    ntfy(
        api="https://ntfy.sh/xxxxx",
        title="直播推送",
        content="xxx已开播",
    )

    # PushPlus推送通知
    pushplus_token = ''  # 替换成自己的PushPlus Token，获取地址：https://www.pushplus.plus/
    # pushplus(pushplus_token, send_title, send_content)
