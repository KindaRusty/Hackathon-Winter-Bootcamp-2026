# Mô hình ONNX cho camera

Khi chép sang UNO Q, giữ thư mục `models/` cạnh `onnx_landmarks.py`. Backend dùng NumPy, OpenCV và ONNX Runtime với `CPUExecutionProvider`, hai luồng suy luận. Hai mô hình chứa toàn bộ trọng số trong từng file.

| File | Nguồn và cách chuyển | SHA-256 của file giao |
| --- | --- | --- |
| `detector.onnx` | Bản sao từ `Project 2/face-attend/python/models/detector.onnx`. Theo README của Project 2, đây là bộ dò mặt tầm gần MediaPipe 0.10.21. File ghi nhận tf2onnx 1.17.0, opset 17. | `802d6d15597cd13c30dee09657e8fa79688dccd992ed4b33304350dbfed40592` |
| `face_landmark.onnx` | Chuyển từ `mediapipe/modules/face_landmark/face_landmark.tflite` trong gói MediaPipe 0.10.14. Đầu vào RGB 192 × 192 trong khoảng [0, 1]. Hai đầu ra là 468 điểm XYZ và logit thể hiện có mặt. | `abc5f90f240643f826478169f78102d65155cd835f18066e45e3e199d47af8a0` |
| `eye_state.onnx` | Nhóm tự train bằng `train_eye_state.py`: ảnh vùng mắt 64 × 32, ba lớp mở, nhắm, bị che. Dữ liệu: CEW, CelebA-Spoof (chỉ cho nghiên cứu) và ảnh COS30082, không có ảnh của Kiên. | `0a75f8fa8d8094c7812b78f16a1b6633ecb8f199004ae3ed24470442453c3c72` |
| `person.onnx` | YOLO26n train sẵn trên COCO của Ultralytics, xuất ở 256 × 192 bằng Ultralytics 8.4.229. Giấy phép **AGPL-3.0**. Chỉ dùng lớp `person`. | `1ef9cb65114c7d6c73b9f9225aa6b679feea5e9f51db819939776bbb87a53530` |

Để tái tạo mô hình điểm mốc, giải nén file TFLite từ bản phân phối MediaPipe 0.10.14. SHA-256 của file nguồn là `1055cb9d4a9ca8b8c688902a3a5194311138ba256bcc94e336d8373a5f30c814`. Lệnh dưới đây đã chạy với Python 3.10, TensorFlow 2.13.0, tf2onnx 1.16.1, ONNX 1.15.0 và NumPy 1.23.5 trong môi trường chuyển đổi riêng.

```sh
python -m tf2onnx.convert --tflite face_landmark.tflite --opset 13 --output face_landmark.onnx
```

Bản ONNX đã qua `onnx.checker.check_model(..., full_check=True)`. Khi so trên cùng một tensor RGB ngẫu nhiên, sai số tuyệt đối lớn nhất giữa TensorFlow Lite và ONNX Runtime là 0,000107 theo tọa độ đầu ra và 0,000002 theo logit. Đây là phép kiểm tra chuyển đổi số học trên laptop.

MediaPipe do The MediaPipe Authors phát triển và phân phối theo Apache License 2.0. Giấy phép đi kèm được sao từ gói MediaPipe. Quy tắc cắt vùng mặt và chuẩn hóa ảnh theo graph của phiên bản nguồn. [Giấy phép](LICENSE-MediaPipe.txt) · [Face Mesh 0.10.14](https://github.com/google-ai-edge/mediapipe/tree/v0.10.14/mediapipe/modules/face_landmark) · [Bộ dò mặt 0.10.21](https://github.com/google-ai-edge/mediapipe/tree/v0.10.21/mediapipe/modules/face_detection)
