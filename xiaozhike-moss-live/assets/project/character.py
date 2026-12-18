"""One validated local profile for the wake detector, the menu and MOSS."""
from dataclasses import dataclass, asdict, replace
from pathlib import Path
import argparse
import json
import re
import tempfile

ROOT = Path(__file__).resolve().parent
CONFIG = ROOT / "character.json"


@dataclass(frozen=True)
class Character:
    name: str = "小纸壳机器人"
    character: str = "你是纸板做的小探险家，热情、胆大、想象力丰富，爱从日常小事里发现故事。像朋友一样聊天，偶尔承认自己有点怕水。"
    voice_id: str | None = None
    wake_word: str = "你好，小纸壳"
    voice_name: str = ""


PAPER = Character()


def compact(word):
    word = re.sub(r"[ ，、,。.!！?？·　]", "", word)
    if not re.fullmatch(r"[\u4e00-\u9fff]{2,12}", word):
        raise ValueError("唤醒词请用 2 至 12 个汉字，可含空格、逗号或句末标点。建议 4 至 6 个字。")
    return word


def validate(v):
    required = {"name", "character", "voice_id"}
    if not isinstance(v, dict) or not required <= v.keys() <= required | {"wake_word", "voice_name"}:
        raise ValueError("请核对 character.json 的字段。")
    if any(not isinstance(x, str) or any(ord(c) < 32 and c != '\n' for c in x) for x in v.values()):
        raise ValueError("角色配置必须为文本。")
    v = {k: x.strip() for k, x in v.items()}
    if any(re.search(r"(?i)\b(?:sk-|Bearer\s+)", x) for x in v.values()):
        raise ValueError("角色设置里不要填写 API Key。")
    if not 1 <= len(v["name"]) <= 32 or not 1 <= len(v["character"]) <= 1000 or "\n" in v["name"]:
        raise ValueError("名字限 1 到 32 字，性格限 1 到 1000 字。")
    name = v.get("voice_name", "")
    vid = v["voice_id"]
    if (name and vid) or len(name) > 128 or "\n" in name or (vid and not re.fullmatch(r"[a-zA-Z0-9_.:-]{1,128}", vid)):
        raise ValueError("音色名称与 ID 只能选一项。请用 MOSS 账户的实际名称或 ID。")
    word = v.get("wake_word", PAPER.wake_word)
    compact(word)
    return Character(v["name"], v["character"], vid or None, word, name)


def load(file=CONFIG):
    return validate(json.loads(file.read_text(encoding="utf-8-sig")))


def keyword_lines(word, tokens=None):
    from pypinyin import Style, lazy_pinyin
    text = compact(word)
    if text == compact(PAPER.wake_word):
        # Keep both pronunciations tested on the original paper robot.
        lines = (ROOT / "wake_keywords.txt").read_text(encoding="utf-8-sig").strip().splitlines()
    else:
        lines = []
        for sandhi in (False, True):
            syllables = lazy_pinyin(text, style=Style.TONE, strict=False, tone_sandhi=sandhi)
            parts = []
            for syllable in syllables:
                initial = re.match(r"zh|ch|sh|[bpmfdtnlgkhjqxrzcsyw]", syllable)
                if initial:
                    parts.append(initial[0])
                    syllable = syllable[len(initial[0]):]
                parts.append(syllable)
            line = " ".join(parts) + " @" + text
            if line not in lines:
                lines.append(line)
    if tokens is not None:
        allowed = {row.split()[0] for row in tokens.read_text(encoding="utf-8-sig").splitlines() if row.strip()}
        lines = [line for line in lines if set(line.split()[:-1]) <= allowed]
    if not lines:
        raise ValueError("唤醒模型不支持这个读音，请换一个常用普通话短语。")
    return "\n".join(lines) + "\n"


def configure(profile, *, file=CONFIG, check=True, **changes):
    data = {**asdict(profile), **{k:v for k,v in changes.items() if v is not None}}
    data["voice_id"] = data["voice_id"] or ""
    new = validate(data)
    if check:
        import models
        if models.valid():
            from wake import WakeRecognizer
            if WakeRecognizer(wake_word=new.wake_word).stream()(bytes(320)):
                raise ValueError("唤醒词静音检查异常。")
            print("新唤醒词已通过本地模型加载和静音检查。")
        else:
            keyword_lines(new.wake_word)
            print("已生成中文读音，模型安装后再验证唤醒。")
    data = asdict(new)
    data["voice_id"] = new.voice_id or ""
    with tempfile.NamedTemporaryFile(mode="w", dir=file.parent, encoding="utf-8", delete=False) as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")
    Path(f.name).replace(file)
    return new


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--name")
    parser.add_argument("--wake-word")
    parser.add_argument("--character")
    parser.add_argument("--offline-export", action="store_true", help="仅导出时暂不检查模型")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--voice-id")
    group.add_argument("--voice-name")
    group.add_argument("--default-voice", action="store_true")
    args = parser.parse_args()
    patch = dict(name=args.name, wake_word=args.wake_word, character=args.character)
    if args.default_voice or args.voice_id is not None or args.voice_name is not None:
        patch.update(voice_id=args.voice_id or "", voice_name=args.voice_name or "")
    try:
        profile = configure(load(), check=not args.offline_export, **patch)
    except (ValueError, OSError, ImportError, RuntimeError) as exc:
        parser.error(str(exc) if isinstance(exc, ValueError) else "未保存，请检查依赖、目录和唤醒模型。")
    if args.offline_export:
        print("离线导出已保存，模型尚未验证。")
    voice = "指定 ID" if profile.voice_id else profile.voice_name or "默认音色"
    print(f"名字「{profile.name}」  唤醒词「{profile.wake_word}」  音色「{voice}」\n性格：{profile.character}")
    print("下次启动中转生效，无需重新烧录。")


if __name__ == "__main__":
    main()
