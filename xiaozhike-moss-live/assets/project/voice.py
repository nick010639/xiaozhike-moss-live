"""Resolve an exact account voice name when the user starts the local relay."""
import json
import urllib.request
from dataclasses import replace


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def fetch(key, offset):
    url = f"https://api.mosi.cn/v1/audio/voices?limit=150&offset={offset}"
    request = urllib.request.Request(url, headers={"Authorization": "Bearer " + key})
    with urllib.request.build_opener(NoRedirect).open(request, timeout=10) as response:
        return json.loads(response.read(2_000_000))


def resolve(profile, key):
    if not profile.voice_name:
        return profile
    found = set()
    offset = 0
    for _ in range(100):
        try:
            page = fetch(key, offset)
            rows = page["data"]
            if not isinstance(rows, list) or not isinstance(page.get("has_more"), bool):
                raise ValueError()
            for row in rows:
                if row.get("name") == profile.voice_name and isinstance(row.get("id"), str) and row["id"]:
                    found.add(row["id"])
        except Exception:
            raise ValueError("音色列表查询失败。请检查网络和密钥，或选 5 设置音色 ID。") from None
        if len(found) > 1:
            raise ValueError("同名音色不止一个，请选 5 改用音色 ID。")
        if not page["has_more"]:
            if not found:
                raise ValueError("此账号没有完全同名的音色，请选 5 核对名称、填 ID 或恢复默认。")
            return replace(profile, voice_id=found.pop(), voice_name="")
        if not rows:
            break
        offset += len(rows)
    raise ValueError("未能查完音色列表，请用音色 ID。")
