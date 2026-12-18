"""Verify and install the optional official Chinese wake model. No tar extraction to disk."""
from pathlib import Path
import hashlib
import sys
import tarfile
from tempfile import TemporaryDirectory
import urllib.request

ROOT = Path(__file__).resolve().parent
DEST = ROOT / "wake-model"
NAME = "sherpa-onnx-kws-zipformer-wenetspeech-3.3M-2024-01-01"
URL = "https://github.com/k2-fsa/sherpa-onnx/releases/download/kws-models/" + NAME + ".tar.bz2"
TAR_SHA = "b2f7c89690dc8ce4c6ed6afeab7cd800c36ad1421fb6b6302b4a4b194cf7f35f"
HASHES = {
    "tokens.txt": "72316508d9119696145abc6f1f8cdc46287535c34e5ce7e595f845cb1499cf2e",
    "decoder.int8.onnx": "ed83454004d5bd16d831eaf00adcd181ed7734886aab6ef440f3ffa5aa3cfe3b",
    "encoder.int8.onnx": "dd784973fc9d2fabb3b800d6dcd20fc3b0ca84f8e2415afe54b032878e447f4d",
    "joiner.int8.onnx": "f79760052b87239e325f0567c752ad3130b30d92effb847d4307743c20c59a24",
}


def valid(folder=DEST):
    return all((folder / f).is_file() and hashlib.sha256((folder / f).read_bytes()).hexdigest() == h
               for f, h in HASHES.items())


def install(source=None):
    if valid():
        print("本地唤醒模型校验通过。")
        return
    if DEST.exists():
        raise ValueError("已有 wake-model 文件不完整，保留原目录，请先单独核对。")
    with TemporaryDirectory(dir=ROOT) as tmp:
        if source is None:
            print("下载官方中文唤醒模型，约 33 MB。", flush=True)
            source = Path(tmp) / "kws.tar.bz2"
            with urllib.request.urlopen(URL, timeout=45) as resp, source.open("xb") as out:
                if not resp.url.startswith("https://"):
                    raise ValueError("需要 HTTPS。")
                while data := resp.read(262144):
                    if out.tell() + len(data) > 34000000:
                        raise ValueError("文件过大。")
                    out.write(data)
        with open(source, "rb") as f:
            if hashlib.file_digest(f, "sha256").hexdigest() != TAR_SHA:
                raise ValueError("模型压缩包校验失败。")
            f.seek(0)
            stage = Path(tmp) / "verified"
            stage.mkdir()
            with tarfile.open(fileobj=f, mode="r:bz2") as archive:
                for name in HASHES:
                    member = NAME + "/" + name.replace(".int8.", "-epoch-12-avg-2-chunk-16-left-64.int8.")
                    item = archive.getmember(member)
                    if not item.isfile() or item.size > 5000000:
                        raise ValueError("模型文件异常。")
                    (stage / name).write_bytes(archive.extractfile(item).read())
            if not valid(stage):
                raise ValueError("唤醒模型内容不匹配。")
            stage.rename(DEST)
    print("已安装并校验中文唤醒模型。")


if __name__ == "__main__":
    try:
        install(sys.argv[1] if len(sys.argv) > 1 else None)
        from wake import WakeRecognizer
        detector = WakeRecognizer().stream()
        if detector(bytes(320)):
            raise ValueError("静音测试异常。")
        print("本地唤醒引擎加载成功。")
    except Exception as exc:
        print(f"唤醒模型暂不可用（{type(exc).__name__}）。可稍后重试或用菜单 4 直接对话。")
        sys.exit(1)
