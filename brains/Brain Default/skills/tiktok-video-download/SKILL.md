---
name: tiktok-video-download
group: Video
description: >-
  Tải video TikTok (một hoặc nhiều link) về máy dạng MP4 ưu tiên h264 có tiếng, có thể chỉ lấy MP3.
  Dùng khi người dùng đưa link video TikTok và nói tải video tiktok, lưu video này, download tiktok, lấy mp3 từ tiktok.
  Chỉ dùng cho từng video lẻ, không crawl cả kênh.
---

# tiktok-video-download

Tải từng video TikTok (tiktok.com, vm.tiktok.com, vt.tiktok.com) về máy dạng MP4 (hoặc chỉ lấy âm thanh MP3) bằng yt-dlp. Nguồn: bộ `video-download-kit` (đã rà mã: chỉ gọi yt-dlp, không chạy gì khác). Máy cần Python 3 và `yt-dlp` (`py -3 -m pip install -U "yt-dlp[default,curl-cffi]"`), ffmpeg để ghép tiếng và hình.

```
py -3 "<thư mục skill>\scripts\download.py" "<LINK>" --out "C:\Users\admin\Downloads\video-tai-ve"
```
`<thư mục skill>` là thư mục chứa file SKILL.md này.
- Nhiều link: ghi nối tiếp, hoặc `--file links.txt` (mỗi dòng 1 link, dòng bắt đầu bằng `#` là ghi chú).
- Luôn truyền `--out "C:\Users\admin\Downloads\video-tai-ve"` để video không lẫn vào brain. File đã có thì bỏ qua. Tên file: `<tác giả> - <id>.mp4`.
- `--audio` chỉ lấy `.mp3`; `--info` chỉ xem thông tin, không tải.
- Bài slideshow ảnh: TikTok chỉ trả nhạc nền nên ra file mp3 hoặc ảnh, không phải video.
- Video riêng tư, nhóm kín: thêm `--browser chrome` (hoặc `edge`) khi trình duyệt đã đăng nhập, hoặc `--cookies file.txt`. Cookie là thông tin đăng nhập: không gửi cho ai, không lưu trong brain.
- Lỗi "Cannot parse" hoặc "Unable to extract": cập nhật yt-dlp bằng lệnh pip ở trên rồi thử lại. Lỗi 403, 429 hoặc "IP blocked": đợi vài phút, đổi mạng.

## Quy tắc dùng
- Chỉ tải video của chính người dùng hoặc video được phép sử dụng. Video của người khác chỉ để tham khảo, phân tích; không đăng lại hoặc dựng lại nguyên si.
- Chỉ tải từng link người dùng đưa; không crawl cả kênh hoặc trang.
- Tải xong báo đường dẫn file cho người dùng.
