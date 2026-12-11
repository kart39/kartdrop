<p align="center"><img src="icon.png" width="96" alt="kart drop"></p>

<h1 align="center">kart drop</h1>

<p align="center">Chuyển file & ảnh chụp màn hình giữa <b>Mac và PC</b> qua mục <b>Saved Messages</b> trong Telegram của bạn.</p>

Kéo‑thả file (hoặc dán ảnh chụp màn hình) vào kart drop trên máy này → mở
kart drop ở máy kia là thấy và tải về. Không cần dịch vụ lưu trữ nào khác:
Telegram chính là "thư mục chung".

## Tính năng

- **File lớn tới ~2 GB** (4 GB với Telegram Premium).
- **Nhanh:** truyền song song tới 8 kết nối — đo thực tế **~18 MB/s gửi lên,
  ~19 MB/s tải về**, nhanh hơn ~8–10 lần cách gửi tuần tự thông thường.
- **Dán link, chữ hoặc ảnh** vào app ở máy này → máy kia **copy lại ngay trong app**, ảnh giữ nguyên chất lượng, chữ giữ nguyên từng ký tự.
- **App desktop thật** cho Windows và macOS (cửa sổ riêng, không cần trình duyệt).
- Kéo‑thả vào bất kỳ đâu trong cửa sổ, dán ảnh bằng Ctrl+V / ⌘V, chọn file.
- Giao diện **Tự động / Sáng / Tối**, tuỳ chọn **tự mở khi bật máy**.
- **Chỉ đọc/ghi Saved Messages** — không chạm vào bất kỳ chat nào khác.

## Tải về

Vào mục **[Releases](../../releases)**:

| Máy | Tải gì |
|---|---|
| **Windows 10/11** | `kartdrop-windows.exe` — nháy đúp là chạy, không cần cài gì. |
| **macOS** | `kartdrop-mac.zip` — build 1 lần trên Mac (xem bên dưới). |

> App chưa được ký số. Windows có thể hiện *“Windows protected your PC”* →
> bấm **More info → Run anyway**. Trên Mac, app tự build trên máy bạn sẽ mở
> bình thường.

## Bắt đầu

1. **Lấy api_id / api_hash** (miễn phí, 1 lần): vào https://my.telegram.org →
   *API development tools* → tạo app (Platform: *Desktop*) → copy **api_id** và
   **api_hash**. Mỗi người dùng nên tự tạo bộ mã của riêng mình.
2. Mở kart drop → dán api_id + api_hash.
3. Nhập số điện thoại (`+84…`) → nhập mã Telegram gửi về → (nếu có) mật khẩu
   2 bước.

Làm y hệt trên máy thứ hai với **cùng tài khoản** là hai máy thấy chung danh
sách file.

## Dùng hằng ngày

- **Gửi:** kéo‑thả file vào cửa sổ, bấm *chọn file*, hoặc dán ảnh chụp màn hình.
  Nhiều file được xếp hàng gửi lần lượt (mỗi file đã dùng nhiều kết nối song song).
- **Nhận:** bấm nút tải về → file lưu vào `Downloads/kartdrop/files` (đổi được ở
  chân trang).
- Thanh tiến trình hiện tốc độ MB/s.
- **Gửi link:** dán (Ctrl+V / ⌘V) hoặc kéo thả một link (`http://`, `https://`, `www.`) vào cửa sổ. Dán nhiều dòng thì mỗi dòng là một link.
- **Gửi chữ:** dán một đoạn chữ bất kỳ (nhiều dòng, có tiếng Việt, emoji, code đều được) vào cửa sổ; tối đa 4096 ký tự một lần (giới hạn của Telegram). Chữ gửi nguyên văn, không bị Telegram đổi định dạng.
- **Copy lại ở máy kia:** link, chữ và ảnh hiện trong danh sách; bấm nút **copy** để đưa link hoặc ảnh vào clipboard, rồi dán vào bất kỳ đâu. Ảnh có hình thu nhỏ để dễ chọn.

### Chất lượng ảnh

- Ảnh dán vào được gửi **nguyên bản** (dạng file, Telegram không nén).
- Khi copy ra, app lấy **ảnh gốc** (không dùng bản thu nhỏ). Clipboard chỉ nhận PNG: ảnh PNG được đưa vào **giống hệt từng byte**; ảnh JPEG/WebP được lưu thành PNG **không nén mất dữ liệu**, cùng kích thước, điểm ảnh y hệt.
- Cần đúng file gốc (đúng định dạng, đúng dung lượng) thì dùng nút **tải về**.
- Ảnh gửi từ điện thoại bằng chế độ "ảnh" của Telegram đã bị Telegram nén sẵn; app không khôi phục được phần đã mất đó. Copy ảnh tối đa 50 MB.

## Build trên macOS

Cần **Python 3.9+** (https://www.python.org/downloads/).

```bash
unzip kartdrop-mac.zip && cd kartdrop-mac   # hoặc dùng thư mục repo này
chmod +x build_mac.command
./build_mac.command
```

Xong thì kéo `dist/kart drop.app` vào **Applications**.

> App build trên Mac chip Apple (M1/M2…) chỉ chạy trên Mac chip Apple; build
> trên Mac Intel chỉ chạy trên Mac Intel.

## Build trên Windows

```bash
pip install "telethon>=1.36,<2" cryptg pywebview pyinstaller pillow
python build.py      # -> dist\kart drop.exe
```

## Chạy từ mã nguồn (không đóng gói)

```bash
pip install "telethon>=1.36,<2" cryptg
python app.py        # giao diện mở trong trình duyệt
```

## Phạm vi truy cập & bảo mật

- App hiện trong danh sách: file, ảnh, link và **các tin nhắn chữ trong Saved Messages** (kể cả ghi chú bạn tự lưu từ điện thoại). Các loại khác như bình chọn, vị trí không hiển thị.
- Mọi lệnh gọi Telegram chỉ dùng một chat duy nhất: **Saved Messages**
  (`SAVED = "me"` trong `app.py`); không có chỗ nào nhận chat từ giao diện.
- App tắt nhận cập nhật (`receive_updates=False`) nên Telegram không gửi tin
  nhắn của các chat khác về app.
- Trước khi xoá/tải, app kiểm tra file đó thật sự nằm trong Saved Messages (ID
  tin nhắn chat cá nhân là chung toàn tài khoản, nên bước này chặn việc chạm
  nhầm chat khác).
- api_id/api_hash và phiên đăng nhập chỉ nằm trên máy, trong `~/.kartdrop`.
  File `user.session` như chìa khoá tài khoản — đừng chia sẻ. Không có gì trong
  số đó nằm trong file app.
- Server nội bộ chỉ nghe ở `127.0.0.1`, kiểm tra Host (chống DNS rebinding) và
  yêu cầu header riêng, nên trang web khác không gọi được.
- Thu hồi phiên bất cứ lúc nào: Telegram → Settings → Devices → **kart drop**,
  hoặc bấm *đăng xuất* trong app.

> Đăng nhập bằng tài khoản cá nhân thì về kỹ thuật Telegram cấp quyền cho cả tài
> khoản; giới hạn “chỉ Saved Messages” do **code của app** đảm bảo.

## Cấu trúc

| File | Vai trò |
|---|---|
| `app.py` | Server nội bộ (thư viện chuẩn Python) + API + đăng nhập Telegram |
| `transfer.py` | Gửi/tải song song nhiều kết nối, có retry & fallback |
| `desktop.py` | Cửa sổ app desktop (pywebview), tự mở khi bật máy |
| `static/` | Giao diện (HTML/CSS/JS thuần) |
| `build.py` | Đóng gói bằng PyInstaller |
| `build_mac.command` | Build 1 chạm trên Mac |
| `icon.png` | Biểu tượng app |

Phụ thuộc lúc chạy: chỉ **Telethon** (+ **cryptg** để mã hoá nhanh). Bản desktop
dùng thêm **pywebview**.

## Gỡ rối

| Vấn đề | Cách xử lý |
|---|---|
| `api_id/api_hash không hợp lệ` | Kiểm tra lại ở my.telegram.org. |
| Không nhận được mã | Mã được gửi **trong app Telegram**, không phải SMS. |
| Tốc độ chậm / báo thiếu cryptg | Cài `pip install cryptg` (bản .exe đã có sẵn). |
| App báo lỗi khởi động | Xem `~/.kartdrop/kartdrop.log`. |
| Làm lại từ đầu | Xoá thư mục `~/.kartdrop`. |
