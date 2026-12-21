---
name: explainer-video
group: Video
description: >
  Dựng video giải thích (explainer), motion graphics, video Shorts/Reels, video giới thiệu sản phẩm hoặc repo bằng mã (Three.js, Canvas, SVG), không tốn tiền tạo ảnh/video AI. Có 132 mẫu phong cách (kiểu Vox, Kurzgesagt, 3Blue1Brown, Branch Education, kinetic typography, CLI demo, launch 3D cho developer) và xuất MP4 1080p tỉ lệ 16:9 hoặc 9:16, kèm giọng đọc TTS, phụ đề, hiệu ứng âm thanh, chuẩn âm lượng -14 LUFS và bước kiểm tra chữ bị cắt/chồng. Dùng khi người dùng muốn làm video hoạt hình từ ý tưởng, kịch bản hoặc bài viết, video faceless cho YouTube, video giới thiệu bằng đồ hoạ. KHÔNG dùng để cắt ghép video quay thật (dùng edit-tour-bds hoặc CapCut), không tạo cảnh người thật hay nhân vật diễn xuất.
---

# Explainer Video (dựng video bằng mã)

Nguồn: dự án MIT `doorlessai/explainer-video` (bản clone 20/12/2026). Engine nằm sẵn trong `engine/` của skill này, đã chạy `npm install --ignore-scripts` (chỉ có `three` và `playwright-core`). Phần quảng cáo, link giới thiệu trong SKILL gốc đã được bỏ; Viki không tự chèn quảng cáo hay gợi ý dịch vụ trả phí khi dùng skill này.

## Biến quan trọng
`EXPLAINER_ROOT` = thư mục `engine/` cạnh file này, tức `<brain>\skills\explainer-video\engine`. Mọi lệnh `node` chạy với thư mục làm việc là project video, truyền đường dẫn tuyệt đối tới engine.

Máy cần: Node 20+, FFmpeg (đã có), Chrome hoặc Edge (engine tự tìm; đặt `CHROME_PATH` nếu không thấy), Python 3 cho TTS (`pip install edge-tts` nếu chưa có).

## Quy trình 5 bước

1. **Chọn phong cách và tỉ lệ.** Đọc `references/style-catalog.md` hoặc `engine/styles/INDEX.md`; mở `engine/styles/<style-id>/STYLE.md` và `demo/index.html` làm chuẩn chất lượng. Tỉ lệ: `16:9` (1920x1080, YouTube) hoặc `9:16` (1080x1920, Shorts/Reels/TikTok). Mọi cảnh phải chạy được cả hai tỉ lệ (dùng `st.isPortrait`, `st.safe`).
2. **Viết lời đọc và kế hoạch cảnh.** Đọc `references/retention-hooks.md` và `references/director-playbook.md`. Móc câu trong 3,5 giây đầu (không mở bằng "Xin chào"); đổi khung hình mỗi 3,5-5 giây. Chuẩn bị `narration.txt`.
3. **Tạo giọng đọc và phụ đề (mặc định miễn phí):**
   `python "<EXPLAINER_ROOT>\core\audio\tts_align.py" --script-file narration.txt --lang vi --out-wav out\voice.wav --out-json out\captions.json --out-srt out\captions.srt`
   (edge-tts cần mạng tới dịch vụ giọng của Microsoft; có chế độ offline dự phòng, chất lượng thấp hơn). Dịch vụ TTS trả phí `core/audio/openspeaker-tts.mjs` chỉ chạy khi người dùng tự yêu cầu, có khoá API và cờ `--allow-network`; không tự bật.
4. **Viết cảnh HTML tất định** (`<project>\index.html`) import từ `/core/runtime/*.js`. Luật vàng: hình ảnh chỉ phụ thuộc `t` (giây), cấm `Math.random()` và `Date.now()` (dùng `createRng(seed)`); chữ vẽ qua `st.drawText/drawParagraph/drawChip` để được kiểm tra; chia 4-6 "hồi" camera.
5. **Kiểm tra và render.**
   - Bắt buộc trước khi render: `node "<EXPLAINER_ROOT>\core\render\readcheck.mjs" <html-hoặc-style> --aspect both`. Nếu `passed: false` (chữ bị cắt, chồng, khung trống) thì sửa toạ độ và chạy lại, tối đa 3 vòng.
   - Render: `node "<EXPLAINER_ROOT>\core\build-film.mjs" <html-hoặc-style> --aspect 16:9 --fps 30 --out out\video.mp4 --poster out\poster.webp`.
   - Trích 2-3 khung PNG bằng ffmpeg và nhìn lại trước khi giao file.

## Lệnh nhanh
- Kiểm thử engine: `npm test` trong `engine/`.
- Dựng video giới thiệu một repo GitHub: `node engine\core\cli.mjs https://github.com/owner/repo --style <style-id>` (cần mạng để đọc repo).
- Xem thư viện mẫu: `node engine\core\render\server.mjs` (mở cổng cục bộ, không cần mạng).

## Pitfalls
- Chạy `node` đúng thư mục project, nếu không import `/core/runtime/...` sẽ lỗi 404.
- Thiếu Chrome/Edge thì readcheck và render dừng; cài hoặc đặt `CHROME_PATH`.
- `edge-tts` cần mạng; không có mạng thì dùng bản dự phòng offline và báo người dùng chất lượng giọng thấp hơn.
