"""Tai 1 hoac nhieu video Facebook (link don) ve may bang yt-dlp.

  py -3 download.py "<link>" ["<link2>" ...] [--file links.txt] [--out THU_MUC]
                    [--cookies cookies.txt | --browser chrome|edge|firefox] [--audio] [--info]

Mac dinh luu vao thu muc ./downloads (tinh tu noi chay lenh). Ten file: <tac gia> - <id>.<duoi>
Chay lai duoc: file da co thi bo qua.
"""
import argparse
import os
import re
import sys
import time

try:
    import yt_dlp
except ImportError:
    sys.exit("Chua cai yt-dlp. Bam dup CAI-DAT.bat o thu muc goc cua bo cai, hoac chay: py -3 -m pip install -U yt-dlp")

PLATFORM = "facebook"
HOSTS = {"tiktok": ("tiktok.com",), "facebook": ("facebook.com", "fb.watch", "fb.com")}
ENV_COOKIES = {"tiktok": "TIKTOK_COOKIES", "facebook": "FACEBOOK_COOKIES"}
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36")
# TikTok: uu tien h264 co tieng (h265/bytevc1 hay mat tieng khi ghep)
FORMATS = {
    "tiktok": "best[vcodec^=h264][acodec!=none]/best[vcodec^=avc][acodec!=none]/best[acodec!=none]/best",
    "facebook": "bv*+ba/b",
}


def read_links(args) -> list:
    links = list(args.urls)
    if args.file:
        with open(args.file, encoding="utf-8-sig") as f:
            links += [ln.strip() for ln in f if ln.strip() and not ln.lstrip().startswith("#")]
    out, seen = [], set()
    for u in links:
        u = u.strip().strip('"')
        if u and u not in seen:
            seen.add(u)
            out.append(u)
    return out


def host_ok(url: str) -> bool:
    return any(h in url.lower() for h in HOSTS[PLATFORM])


def build_opts(args, outdir: str) -> dict:
    opts = {
        "quiet": True, "no_warnings": True, "noprogress": True,
        "outtmpl": os.path.join(outdir, "%(uploader|video)s - %(id)s.%(ext)s"),
        "restrictfilenames": False, "windowsfilenames": True,
        "format": FORMATS[PLATFORM], "merge_output_format": "mp4",
        "retries": 3, "http_headers": {"User-Agent": UA},
        "overwrites": False,
    }
    cookies = args.cookies or os.environ.get(ENV_COOKIES[PLATFORM], "")
    if cookies:
        if not os.path.isfile(cookies):
            sys.exit(f"Khong thay file cookie: {cookies}")
        opts["cookiefile"] = cookies
    elif args.browser:
        opts["cookiesfrombrowser"] = (args.browser,)
    if args.audio:
        opts["format"] = "ba/b"
        opts["postprocessors"] = [{"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "192"}]
    return opts


def hint(err: str) -> str:
    e = err.lower()
    if "ip address is blocked" in e or "http error 403" in e or "429" in e:
        return "TikTok/Facebook dang chan tam IP nay. Doi vai phut, doi mang (4G/VPN) hoac dung cookie."
    if "login" in e or "private" in e or "cookies" in e or "log in" in e or "not available" in e:
        return "Video rieng tu / chi ban be / can dang nhap. Dung --browser chrome (hoac edge) hoac --cookies file.txt."
    if "unsupported url" in e:
        return "Link khong dung dang video don. Hay mo video roi sao chep link tu thanh dia chi."
    if "cannot parse" in e or "unable to extract" in e:
        return "Co the nen tang vua doi giao dien. Bam dup CAP-NHAT-YTDLP.bat roi thu lai."
    if "ffmpeg" in e:
        return "Thieu ffmpeg. Bam dup CAI-DAT.bat de cai."
    return ""


def fetch(url: str, args, outdir: str):
    opts = build_opts(args, outdir)
    last = None
    for attempt in range(3):
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=not args.info)
                if args.info:
                    return info, None
                if info.get("_type") == "playlist":  # album anh / nhieu muc
                    paths = []
                    for e in info.get("entries") or []:
                        for r in (e or {}).get("requested_downloads") or []:
                            paths.append(r.get("filepath"))
                    return info, [p for p in paths if p]
                rd = info.get("requested_downloads") or []
                path = rd[0].get("filepath") if rd else ydl.prepare_filename(info)
                return info, [path]
        except Exception as ex:  # noqa: BLE001
            last = ex
            msg = str(ex).lower()
            if any(k in msg for k in ("private", "unsupported url", "login", "unavailable")):
                break
            time.sleep(2 * (attempt + 1))
    raise last


def main():
    ap = argparse.ArgumentParser(description="Tai video Facebook ve may")
    ap.add_argument("urls", nargs="*", help="link video (co the nhieu link)")
    ap.add_argument("--file", help="file .txt moi dong 1 link")
    ap.add_argument("--out", default="downloads", help="thu muc luu (mac dinh ./downloads)")
    ap.add_argument("--cookies", default="", help="file cookies.txt (video rieng tu)")
    ap.add_argument("--browser", default="", choices=["", "chrome", "edge", "firefox", "brave"],
                    help="lay cookie tu trinh duyet da dang nhap")
    ap.add_argument("--audio", action="store_true", help="chi lay am thanh .mp3")
    ap.add_argument("--info", action="store_true", help="chi xem thong tin, khong tai")
    args = ap.parse_args()

    links = read_links(args)
    if not links:
        ap.error("Chua co link nao. Vi du: download.py \"https://...\"")
    outdir = os.path.abspath(args.out)
    os.makedirs(outdir, exist_ok=True)

    ok = fail = 0
    for i, url in enumerate(links, 1):
        tag = f"[{i}/{len(links)}]"
        if not host_ok(url):
            print(f"{tag} BO QUA (khong phai link {PLATFORM}): {url}")
            fail += 1
            continue
        try:
            info, paths = fetch(url, args, outdir)
            title = (info.get("title") or info.get("description") or "")[:70]
            if args.info:
                print(f"{tag} {info.get('uploader','?')} | {title} | {info.get('duration','?')}s | "
                      f"view={info.get('view_count','?')} | {info.get('id')}")
            else:
                for p in paths or []:
                    print(f"{tag} OK  {p}")
                if not paths:
                    print(f"{tag} Xong nhung khong thay file, kiem tra thu muc {outdir}")
            ok += 1
        except Exception as ex:  # noqa: BLE001
            fail += 1
            msg = str(ex).replace("ERROR: ", "").strip().splitlines()[0][:300]
            print(f"{tag} LOI {url}\n      {msg}")
            h = hint(str(ex))
            if h:
                print(f"      Goi y: {h}")
    print(f"Hoan tat: {ok} thanh cong, {fail} loi. Thu muc: {outdir}")
    sys.exit(1 if fail and not ok else 0)


if __name__ == "__main__":
    main()
