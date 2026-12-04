import json
import os
import random
import time
from datetime import datetime, timezone, timedelta

from proxy_manager import SingBoxProxy, get_public_ip
from renew_worker import run_account_renew
from notifier import send_telegram_report, esc


def mask_ip(ip: str) -> str:
    """脱敏末段，既隐藏完整 IP 又方便核对多账号是否在同网段撞车"""
    if "." in ip:
        parts = ip.split(".")
        if len(parts) == 4:
            return f"{parts[0]}.{parts[1]}.{parts[2]}.*"
    if ":" in ip:
        parts = ip.split(":")
        return ":".join(parts[:3]) + ":*"
    return ip[:8] + "***"


def main():
    raw_accounts = os.environ.get("VEKTAL_ACCOUNTS", "").strip()
    tg_token = os.environ.get("TG_BOT_TOKEN", "").strip()
    tg_chat_id = os.environ.get("TG_CHAT_ID", "").strip()
    skip_jitter = os.environ.get("SKIP_JITTER", "false").lower() == "true"
    notify_only_on_action = os.environ.get("NOTIFY_ONLY_ON_ACTION", "false").lower() == "true"

    if not raw_accounts:
        raise SystemExit("环境变量 VEKTAL_ACCOUNTS 未配置")

    accounts = json.loads(raw_accounts)
    if not isinstance(accounts, list) or not accounts:
        raise SystemExit("VEKTAL_ACCOUNTS 必须是非空 JSON 数组")

    # 1. 启动前随机延迟（1~8 分钟），打散固定 Cron 特征
    if not skip_jitter:
        delay = random.randint(60, 480)
        print(f"[INFO] 风控随机抖动：等待 {delay} 秒后开始执行...")
        time.sleep(delay)

    # 2. 获取 GitHub Runner 真实直连 IP，用于后续防泄漏比对
    direct_ip = get_public_ip()
    print(f"[INFO] GitHub Runner 本机 IP: {mask_ip(direct_ip)}")

    # 3. 乱序执行并记录已使用的出口 IP，防止多账号误绑同一落地节点
    random.shuffle(accounts)
    used_exit_ips: set[str] = set()
    now_str = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M:%S (UTC+8)")

    for idx, acc in enumerate(accounts):
        acc_name = acc.get("name") or acc.get("email") or acc.get("username") or f"Account-{idx+1}"
        node = acc.get("node")

        if not node:
            msg = (
                f"<b>⚠️ VektalNodes 续期风控拦截</b>\n"
                f"账号: <code>{esc(acc_name)}</code>\n"
                f"原因: 未配置独立 sing-box 节点，已禁止直连访问\n"
                f"时间: {now_str}"
            )
            print(f"[WARN] [{acc_name}] 未配置代理节点，已跳过")
            send_telegram_report(tg_token, tg_chat_id, msg)
            continue

        proxy = SingBoxProxy(node_config=node, direct_ip=direct_ip)
        try:
            exit_ip = proxy.start()

            # 同次运行出口 IP 重复熔断，杜绝多号同 IP 串号封禁
            if exit_ip in used_exit_ips:
                raise RuntimeError(
                    f"风控拦截：出口 IP ({mask_ip(exit_ip)}) 与其他账号重复，已中止本次登录，请更换独立节点"
                )
            used_exit_ips.add(exit_ip)

            print(f"[INFO] [{acc_name}] sing-box 就绪，出口 IP: {mask_ip(exit_ip)}")
            res = run_account_renew(acc, proxy_url=proxy.http_proxy_url, exit_ip=exit_ip)
            print(f"[INFO] [{acc_name}] 结果: {res.status} - {res.message}")

            # 若开启仅变动通知且当前为无需续期的 ACTIVE，则静默跳过推送
            if notify_only_on_action and res.status == "ACTIVE":
                pass
            else:
                icon = {"RENEWED": "🎉", "ACTIVE": "✅", "FAILED": "❌"}.get(res.status, "ℹ️")
                caption = (
                    f"<b>{icon} VektalNodes 自动续期报告</b>\n"
                    f"账号: <code>{esc(res.account_name)}</code>\n"
                    f"出口IP: <code>{esc(mask_ip(res.exit_ip))}</code>\n"
                    f"状态: <b>{esc(res.status)}</b>\n"
                    f"详情: {esc(res.message)}\n"
                    f"时间: {now_str}"
                )
                send_telegram_report(tg_token, tg_chat_id, caption, res.screenshot_path)

        except Exception as e:
            err_msg = (
                f"<b>❌ VektalNodes 续期执行失败</b>\n"
                f"账号: <code>{esc(acc_name)}</code>\n"
                f"原因: {esc(e)}\n"
                f"时间: {now_str}"
            )
            print(f"[ERROR] [{acc_name}] {e}")
            send_telegram_report(tg_token, tg_chat_id, err_msg)
        finally:
            proxy.stop()

        # 账号间随机冷却，避免并发或密集请求
        if idx < len(accounts) - 1:
            gap = random.randint(25, 55)
            print(f"[INFO] 账号冷却等待 {gap} 秒...")
            time.sleep(gap)


if __name__ == "__main__":
    main()
