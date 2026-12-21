---
name: giong-doc-edge-tts
group: Video
description: >-
  Tạo file giọng đọc (WAV hoặc MP3) và phụ đề SRT từ một đoạn văn bản bằng edge-tts, có giọng tiếng Việt (nữ HoaiMy, nam NamMinh) và nhiều ngôn ngữ khác, miễn phí, không cần khoá API.
  Dùng khi người dùng muốn đọc một đoạn chữ thành tiếng, làm lời đọc cho video, thử giọng, hoặc cần phụ đề khớp lời đọc. Không dùng để clone giọng riêng.
---

# giong-doc-edge-tts

`edge-tts` gọi dịch vụ đọc chữ của Microsoft Edge: miễn phí, có tiếng Việt, cần Internet (văn bản được gửi lên máy chủ Microsoft nên không đưa nội dung bí mật vào). Không phải API công khai chính thức nên có thể ngừng hoạt động. Không clone được giọng.

## Dùng nhanh
```
python -m edge_tts --voice vi-VN-NamMinhNeural --file loi-doc.txt --write-media out.mp3 --write-subtitles out.srt
```
- Giọng Việt: `vi-VN-HoaiMyNeural` (nữ), `vi-VN-NamMinhNeural` (nam). Xem toàn bộ giọng: `python -m edge_tts --list-voices`.
- Chỉnh tốc độ, cao độ: `--rate=-10%`, `--pitch=+2Hz` (dấu `=` bắt buộc khi giá trị âm).
- Cần WAV cho dựng video: đổi bằng ffmpeg `ffmpeg -i out.mp3 -ar 44100 out.wav`.
- Với skill `explainer-video`, có thể dùng `engine/core/audio/tts_align.py` để ra giọng, phụ đề và mốc thời gian khớp cảnh trong một lệnh.

## Quy tắc
- Cần thư viện: `python -m pip install -U edge-tts` (đã cài trên máy này).
- Lưu file ra thư mục dự án video, không ghi vào brain, trừ khi người dùng yêu cầu.
- Muốn giọng riêng của thương hiệu thì cần công cụ clone giọng, có sự đồng ý của người có giọng (hiện chưa cài).
