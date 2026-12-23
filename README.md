# Program For Student

Web ôn thi trắc nghiệm theo môn học: đăng ký/đăng nhập bằng OTP qua email, làm bài và chấm điểm phía server.

## Cài đặt

```bash
python -m venv .venv
.venv\Scripts\activate          # Windows
source .venv/bin/activate       # macOS/Linux
pip install -r requirements-dev.txt
cp .env.example .env            # rồi điền giá trị thật
```

Tối thiểu cần điền trong `.env`:

- `SECRET_KEY`: `python -c "import secrets; print(secrets.token_hex(32))"`
- `MONGODB_URI`, hoặc khi dev local: `USE_JSON_STORE=1`
- `SMTP_USERNAME` / `SMTP_PASSWORD` (Gmail App Password), hoặc khi dev local: `MAIL_BACKEND=console`

## Chạy

```bash
python app.py                                # dev
gunicorn -w 2 -b 0.0.0.0:8000 app:app        # production
```

Chạy nhiều worker thì đặt `RATELIMIT_STORAGE_URI` sang Redis hoặc MongoDB để giới hạn request dùng chung.

Email được gửi nền mặc định (`MAIL_DELIVERY=background`): mỗi tiến trình có một hàng đợi và một luồng gửi, tự thử lại tối đa 3 lần khi lỗi tạm thời (mất kết nối, SMTP 4xx), không thử lại khi sai mật khẩu SMTP hay địa chỉ bị từ chối. Email đang chờ được gửi nốt khi tắt app bình thường; nếu tiến trình bị kill đột ngột thì người dùng bấm "Gửi lại mã". Trên serverless (Vercel, Lambda) luồng nền bị dừng ngay sau khi trả response, nên phải đặt `MAIL_DELIVERY=sync`.

## Cấu trúc

```
app.py                  Route, cấu hình, giới hạn request
back/auth.py            Đăng nhập, đăng ký, quên mật khẩu (OTP)
back/db.py              MongoStore và JsonStore (chỉ dùng khi dev)
back/mailer.py          Gửi email OTP
back/quiz.py            Nạp đề, ẩn đáp án, chấm điểm, kiểm tra dữ liệu
back/subjects.py        Danh sách môn học
back/tools.py           Chuyển đề .docx sang .json
back/validate_quizzes.py  Kiểm tra file đề
data/quizzes/<slug>.json  Đề thi kèm đáp án (không public)
templates/, static/     Giao diện
tests/                  Unit test
```

## Thêm đề mới

Thả file đề (`.docx` hoặc `.json`) vào `data/incoming/<mã môn>/`, rồi chạy:

```bash
python -m back.import_quiz --inbox --dry-run   # xem trước báo cáo
python -m back.import_quiz --inbox             # ghi thật
```

Hoặc truyền file trực tiếp:

```bash
python -m back.import_quiz de_moi.docx --subject is385
```

Mỗi câu trong đề mới được so với `data/quizzes/<mã môn>.json` (bỏ qua hoa/thường, dấu câu, dấu tiếng Việt và thứ tự lựa chọn):

| Kết quả | Xử lý |
|---|---|
| mới | thêm vào cuối, id nối tiếp |
| gần giống (≥ 90%, chỉnh bằng `--threshold`) | thêm vào và liệt kê trong báo cáo để xem lại |
| trùng | bỏ qua |
| bổ sung đáp án (đề cũ chưa có đáp án) | điền đáp án vào câu cũ |
| xung đột đáp án | không thêm, báo ra, mã thoát 1 |

Chưa có file của mã môn thì tạo mới. Trước khi ghi đè, file cũ được sao lưu thành `.json.bak`. Ảnh được đặt tên theo id mới và không ghi đè ảnh có sẵn. File xử lý xong được chuyển vào `data/incoming/_done/<mã môn>/`; file có xung đột được giữ lại để sửa rồi chạy lại (chạy lại nhiều lần không tạo câu trùng).

Chỉ chuyển một file Word sang JSON (không so sánh):

```bash
python -m back.tools de_thi.docx --mode auto --subject is385 -o out.json --pretty
```

Kiểm tra toàn bộ đề: `python -m back.validate_quizzes`

## Test

```bash
python -m pytest
```
