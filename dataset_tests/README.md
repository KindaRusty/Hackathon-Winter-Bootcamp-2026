# Camera DriveGuard Q

## Cho Hùng (C): dùng `driver_vision.py`

`ArduinoApps/deploy_unoq.ps1` tự thêm camera vào app từ các tệp trong repo. Có thể giải nén thư mục `camera` của gói `results/DriveGuard-camera-*.zip` vào `python/` để dùng bản bàn giao cụ thể. `main.py` đã nối camera với fusion theo mẫu sau.

```python
from arduino.app_peripherals.camera import Camera
from camera.driver_vision import VisionService

camera = Camera("ws://0.0.0.0:8070", resolution=(640, 480), fps=15)   # webcam laptop
camera.start()

def on_vision(message, events):
    ...   # message = {"label": "alert", "confidence": 0.97, "low_light": False, "ts": 1765185600}

vision = VisionService(camera.capture, on_vision).start()
```

`on_vision` chạy ở luồng riêng của camera, nên khóa dữ liệu dùng chung. Image UNO Q cung cấp OpenCV và NumPy, còn `requirements.txt` cài `onnxruntime`. Cổng 8070 nhận webcam laptop, 8080 phục vụ dashboard và 8443 phục vụ camera điện thoại qua HTTPS. Khi đổi người lái, gọi `vision.vision.calibrate()` rồi nhìn thẳng 3 giây.

| `label` | Nghĩa | Hệ thống nên làm |
|---|---|---|
| `alert` | Thấy mắt mở. `confidence` = 0 trong 3 giây đầu lấy chuẩn | `ALERT` |
| `drowsy` | Mắt nhắm từ 1,5 giây, đến khi mở lại. Cúi nhìn xuống lâu cũng tính | `DROWSY`, mode `CAR` |
| `ninja_lead` | Có người nhưng không đánh giá được mắt: kính râm, che mặt, hoặc quá tối (`low_light` = true). `confidence` = 0 là mất hình từ camera | `NINJA_IMU`, dùng IMU |
| `no_driver` | Không thấy mặt và không thấy người trong 3 giây | Chỉ `PARKED` khi IMU cũng báo `idle_parked` |

`confidence` là tỉ lệ khung trong 1 giây gần nhất đồng ý với nhãn, không phải xác suất của model. `events` vẫn có `LOOK_AWAY` nếu muốn cảnh báo quay mặt.

**Hai điều dễ sai:**
1. Trong lúc `CRASH_COUNTDOWN` hoặc `SOS`, **đừng** gửi `ALERT`, `DROWSY`, `NINJA_IMU` hay `PARKED` vào `update_state()`. Server của dashboard coi đó là hủy đếm ngược.
2. Luôn đọc IMU, kể cả khi camera báo `alert` hoặc `no_driver`. Va chạm không phụ thuộc camera.

## Đưa webcam vào UNO Q

Chốt: **stream từ laptop qua cổng 8070**, vì kit không có webcam USB. Dùng cáp USB nên không cần Wi-Fi.

```powershell
.\ArduinoApps\deploy_unoq.ps1 forward
.\.driveguard\Scripts\python.exe dataset_tests\laptop_camera.py
```

Bộ gửi tự nối lại khi app trên board khởi động lại. Nếu sau này có webcam USB và hub cấp nguồn, đổi `Camera("ws://...")` thành `Camera(0, ...)`, các phần khác giữ nguyên.

## Chạy thử khi chưa có board

```powershell
.\.driveguard\Scripts\python.exe dataset_tests\demo_dashboard.py
```

Mở http://localhost:8080. Nhắm mắt 2 giây thì dashboard báo động, đeo kính râm thì chuyển sang Ninja Lead.

## Test của nhóm và script tương ứng

| Test trong `docs/RESULTS_TABLE.md` | Script |
|---|---|
| Test 1: `alert` và `drowsy` | `train_eye_state.py evaluate` (ảnh), `record_eyes.py` rồi `test_team_eyes.py` (video nhóm) |
| Test 2: ánh sáng, quay mặt | `test_ninja.py drawn`, dòng `bare`; `test_team_videos.py` |
| Test 3: Ninja Lead | `test_ninja.py drawn` (vẽ thêm), `test_ninja.py live` (**đeo thật**) |

`test_team_videos.py` và `test_team_eyes.py` đo phần Face Mesh cũ, chưa qua model mắt mới. Trong CSV, `test1` và `test3` là số thứ tự cũ, không trùng Test 1 và Test 3 của nhóm.

**Việc cần cả 4 người, mỗi người khoảng 3 phút**, với khẩu trang và kính râm thật:

```powershell
.\.driveguard\Scripts\python.exe dataset_tests\test_ninja.py live --person Kien
```

Tên dùng: `Kien`, `HungB`, `HungC`, `Thinh`. Script chỉ lưu số đếm vào `results/ninja_live.csv`, không lưu hình.

## Khi có board

1. Chạy `.\ArduinoApps\deploy_unoq.ps1` từ thư mục gốc để đóng gói và chạy app.
2. Trong thư mục `python/camera` của container trên board, chạy `python3 benchmark_vision.py`. Ghi FPS và P95 của bài đo trên ảnh mẫu. Script deploy đóng gói cả script đo và ảnh.
3. Trên laptop cắm USB, chạy `.\.driveguard\Scripts\python.exe dataset_tests\laptop_camera.py --host 127.0.0.1 --port 8070 --source 0 --fps 15`. Chỉ chạy một nguồn ảnh. Sender cần báo đã kết nối và log board cần có `configured=ws, primary=laptop`.
4. Mở `http://localhost:8080/api/state`. Kiểm tra `vision.runtime` là `uno_q`, `camera_source` là `laptop`, và `vision.frames_total` tăng. Nhìn thẳng đến khi `vision.calibrating` chuyển sang `false`. Sau ít nhất 30 giây stream liên tục, ghi `vision.fps_30s` để so với mục tiêu 8 FPS thực trên board.
5. Nhìn thẳng 5 giây, quay trái 4 giây, nhìn thẳng 4 giây, quay phải 4 giây rồi nhìn thẳng lại. Ghi thời điểm **đầu thực sự quay**, dashboard hiện `DISTRACTED` và LED hiện `!`. Với mỗi hướng, kiểm tra cờ `vision.looking_away` bật sau 2 giây, giữ suốt lượt quay dài và tắt khi nhìn thẳng. Thử thêm một lượt quay dưới 1 giây. Dừng sender và mở lại để kiểm tra mất luồng và phục hồi qua cùng cáp USB.

## Phần Face Mesh bên dưới (`eye_features.py`)

`driver_vision.py` dùng lại các luật thời gian của phần này. Chỉ gọi trực tiếp khi không cần định dạng contract.

Chép cả thư mục `camera` trong gói bàn giao. Giữ hai model và file `camera_profile.json` cạnh mã như trong gói. Trong vòng lặp nhận ảnh BGR từ OpenCV, dùng cùng một đối tượng cho các khung liên tiếp.

```python
from camera.eye_features import DriverCamera
camera = DriverCamera(backend="onnx")
info, events = camera.process(frame, t)
```

`t` là số giây tăng dần từ `time.monotonic()` hoặc thời điểm thu khung hình. Mỗi phần tử của `events` là cặp `(tên, giây)`. Sau khi mở, nhìn thẳng và mở mắt trong 3 giây. Gọi `camera.calibrate()` khi đổi người hoặc đổi tư thế camera và `camera.close()` khi đóng ứng dụng.

| Sự kiện | Khi phát |
| --- | --- |
| `EYES_CLOSED` | Mắt dưới 60% mức mở chuẩn trong 1,5 giây. Mở trên 70% để kết thúc lần nhắm |
| `LOOK_AWAY` | Quay mặt liên tục 2 giây, kể cả khi vừa quay ra khỏi khung trong điều kiện đủ sáng |
| `CANNOT_SEE` | Mất mặt hoặc thiếu sáng liên tục 1 giây |
| `CAN_SEE` | Thấy rõ trở lại liên tục 0,5 giây sau `CANNOT_SEE` |

`info["ready"]` cho biết đã lấy được chuẩn. `eye` và `turn` có thể bằng `None` khi chưa có phép đo. `brightness` là mức xám 0–255 đo trên ảnh gốc. Ngưỡng sáng, chế độ CLAHE và ngưỡng quay mặt cho từng backend nằm trong `camera_profile.json`. Khi chưa có hai buổi độc lập hoặc hai người cho test 3, ngưỡng quay mặt ban đầu là 0,25.

## Chạy trên máy Kiên

Các lệnh PowerShell bên dưới chạy từ thư mục repo `Hackathon Winter Bootcamp 2026`.

```powershell
$mp = 'E:\Program\anaconda\envs\smartattend\python.exe'
$dg = '.\.driveguard\Scripts\python.exe'
& $mp .\dataset_tests\demo_webcam.py
```

Phím **C** lấy lại chuẩn, **Q** đóng cửa sổ. Cửa sổ hiển thị độ mở mắt, hướng mặt, độ sáng và phát tiếng khi có cảnh báo. Dùng `--camera 1` để chọn webcam khác hoặc `--backend onnx` với `$dg` để chạy bản ONNX. Bản ONNX cần Python, NumPy, OpenCV và ONNX Runtime CPU. Bản webcam có cửa sổ cần OpenCV có GUI.

`sample_events.jsonl` trong lần bàn giao đầu lấy từ webcam của Kiên. Demo phát lại video đủ sáng buổi 1 theo thời gian thu từng khung, dùng cấu hình ban đầu. File có hai khóa `event` và `t`. Đây là ví dụ đầu vào cho Hùng (C) và Thịnh (D). Khi demo trực tiếp, dùng `--log ten_moi.jsonl` để chỉ định một file mới. Các lần chạy giữ nhật ký riêng.

## Thu video của nhóm

Buổi 1 của Kiên đã có lượt đủ sáng. Để quay tiếp lúc 20:30, chạy hai lượt còn thiếu. Đến buổi 2, ngồi lại vào vị trí và quay cả ba điều kiện.

```powershell
& $mp .\dataset_tests\record_eyes.py --person Kien --session 1 --lighting dark backlit
& $mp .\dataset_tests\record_eyes.py --person Kien --session 2
```

Mỗi thành viên khác dùng tên riêng, ví dụ `--person HungC --session 1`. Để thêm lượt đeo kính, dùng `--session 2 --lighting bright --glasses`. Mở mắt và nhìn thẳng ngay trên màn hình chờ, bấm **Space** khi đã sẵn sàng. Âm trầm báo bắt đầu động tác, âm cao báo mở mắt và nhìn thẳng lại. Mỗi lượt kéo dài khoảng 88 giây. Dùng `--review <thu_muc_luot>` để xem lại video cùng nhãn rồi kiểm tra các đoạn nhắm, quay và nhìn xuống. Video gốc và thời điểm khung nằm trong `datasets/team_eyes/`.

## Chạy lại các bài đo

```powershell
& $mp .\dataset_tests\test_eye_features.py
& $mp .\dataset_tests\test_team_videos.py
& $dg .\dataset_tests\test_team_videos.py --backend onnx
& $mp .\dataset_tests\test_team_eyes.py
& $dg .\dataset_tests\test_team_eyes.py --backend onnx
& $dg .\dataset_tests\compare_backends.py
& $mp .\dataset_tests\test_cew.py
& $mp .\dataset_tests\pack_camera.py
```

Khi chỉ thêm video tự quay, một lệnh sẽ chạy lại test 3 cho cả hai backend, đối chiếu và đóng gói phiên bản mới.

```powershell
& $dg .\dataset_tests\pack_camera.py --refresh-team
```

Test 1 đọc video COS30082 tại chỗ. Trên máy khác chỉ định `--input` cho test 1 và `--cos` cho phép so hai backend. Có thể truyền `--cache .\.driveguard\feature-cache` vào các bài test video để dùng lại số đo khung hình. CSV dùng cho slide nằm ở `results/camera_results.csv`. Các cột tử số, mẫu số, số người và số clip đi kèm từng chỉ số đã đo.

Test 3 giữ riêng từng người nếu có từ hai người. Nếu chỉ có Kiên, dùng buổi đầu để chọn ngưỡng và đánh giá trên buổi sau. Giữ ô kết quả trống cho đến khi đủ dữ liệu. Bản CEW độ phân giải gốc do tác giả cung cấp có 1.192 ảnh mắt nhắm. Chỉ số AUC dùng hai lớp trong cùng bộ ảnh 100×100, có tách tập chọn ngưỡng. Trên slide ghi F. Song et al., *Eyes Closeness Detection from Still Images with Multi-scale Histograms of Principal Oriented Gradients*, Pattern Recognition (2014). [Trang CEW của tác giả](https://parnec.nuaa.edu.cn/_upload/tpl/02/db/731/template731/pages/xtan/ClosedEyeDatabases.html)

## Đo trên UNO Q

Từ **trên board**, mở thư mục `camera` đã giải nén và chạy lệnh sau. Script đọc ảnh chân dung 640×480 đi kèm, làm nóng model rồi đo riêng tốc độ bám mặt liên tục và tốc độ dò lại mặt ở mỗi khung. Kết quả in kèm thiết bị, FPS, độ trễ và thời gian từng phần.

```sh
python3 benchmark_board.py --runs 100 --board-csv camera_results.csv
```

Dùng file CSV kết quả hiện tại của nhóm làm đầu vào nếu muốn ghi thêm các dòng `board` vào cùng bảng. CPU ARM64 trên board cần các thư viện chạy ONNX cài sẵn trước buổi đo. Ảnh benchmark là chân dung phi hành gia Eileen Collins của NASA, được phân phối trong scikit-image. [Nguồn ảnh](https://scikit-image.org/docs/stable/api/skimage.data.html#skimage.data.astronaut)

