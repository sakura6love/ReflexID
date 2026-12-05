import cv2
import numpy as np

def enhance_engraved_code(image_path, output_path=None):
    """
    增强电镀/雕刻 SN 码的可见度
    
    核心原理：
    1. 电镀码是金属表面的凹凸纹理
    2. 凹凸处会改变光线反射方向
    3. 用方向梯度滤波器放大这种变化
    """
    # 读取图像
    img = cv2.imread(image_path)
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    
    # 步骤 1：去噪（保留边缘）
    denoised = cv2.bilateralFilter(gray, 9, 75, 75)
    
    # 步骤 2：计算梯度（Sobel 算子）
    grad_x = cv2.Sobel(denoised, cv2.CV_64F, 1, 0, ksize=3)
    grad_y = cv2.Sobel(denoised, cv2.CV_64F, 0, 1, ksize=3)
    
    # 步骤 3：计算梯度幅度
    grad_magnitude = np.sqrt(grad_x**2 + grad_y**2)
    
    # 步骤 4：归一化到 0-255
    grad_magnitude = np.uint8(255 * grad_magnitude / np.max(grad_magnitude))
    
    # 步骤 5：自适应直方图均衡化（CLAHE）
    # 这一步会让微弱的对比度变得明显
    clahe = cv2.createCLAHE(clipLimit=3.0, tileGridSize=(8,8))
    enhanced = clahe.apply(grad_magnitude)
    
    # 步骤 6：二值化（Otsu 自动阈值）
    _, binary = cv2.threshold(enhanced, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    
    # 步骤 7：形态学操作（连接断裂的笔画）
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (2, 2))
    binary = cv2.morphologyEx(binary, cv2.MORPH_CLOSE, kernel)
    
    if output_path:
        cv2.imwrite(output_path, binary)
    
    return binary


def batch_enhance(input_dir, output_dir, annotations_csv):
    """
    批量增强电镀码照片
    """
    import os
    import csv
    
    os.makedirs(output_dir, exist_ok=True)
    
    with open(annotations_csv, 'r', encoding='utf-8') as f:
        reader = csv.DictReader(f)
        annotations = list(reader)
    
    for ann in annotations:
        # 只处理包含电镀码的照片
        if ann['has_engraved_sn'] != 'yes':
            continue
        
        input_path = os.path.join(input_dir, ann['filename'])
        output_filename = ann['filename'].replace('.jpg', '_enhanced.jpg')
        output_path = os.path.join(output_dir, output_filename)
        
        if not os.path.exists(input_path):
            continue
        
        try:
            enhance_engraved_code(input_path, output_path)
            print(f"✓ {ann['filename']}")
        except Exception as e:
            print(f"✗ {ann['filename']}: {e}")


if __name__ == "__main__":
    # 测试单张图片
    enhance_engraved_code(
        "../dataset/raw/device1_engraved_01.jpg",
        "../dataset/enhanced/device1_engraved_01_enhanced.jpg"
    )
    
    print("请用图片查看器对比原图和增强后的图片")