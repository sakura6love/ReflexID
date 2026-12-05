import cv2
import numpy as np
from paddleocr import PaddleOCR

ocr = PaddleOCR(use_angle_cls=True, lang='en')

def detect_code_regions(image_path):
    """
    检测图像中的 SN 码区域位置
    
    返回: [(x1, y1, x2, y2, type), ...] 
         type 可以是 'engraved' 或 'printed'
    """
    img = cv2.imread(image_path)
    result = ocr.ocr(image_path, cls=True)
    
    regions = []
    if result and result[0]:
        for line in result[0]:
            # 获取文字框坐标
            box = line[0]
            x_coords = [point[0] for point in box]
            y_coords = [point[1] for point in box]
            
            x1, y1 = int(min(x_coords)), int(min(y_coords))
            x2, y2 = int(max(x_coords)), int(max(y_coords))
            
            # 扩展区域（留一些边距）
            margin = 10
            x1 = max(0, x1 - margin)
            y1 = max(0, y1 - margin)
            x2 = min(img.shape[1], x2 + margin)
            y2 = min(img.shape[0], y2 + margin)
            
            # 简单判断是电镀还是印刷（基于区域亮度和对比度）
            region = img[y1:y2, x1:x2]
            gray_region = cv2.cvtColor(region, cv2.COLOR_BGR2GRAY)
            contrast = gray_region.std()
            
            # 对比度低 → 可能是电镀码
            code_type = 'engraved' if contrast < 30 else 'printed'
            
            regions.append((x1, y1, x2, y2, code_type))
    
    return regions


def fuse_dual_code(image_paths, output_path):
    """
    融合多帧照片，生成双码都清晰的合成照片
    
    参数:
        image_paths: 连拍的多张照片路径列表
        output_path: 输出合成照片路径
    """
    # 读取所有图片
    images = [cv2.imread(path) for path in image_paths]
    
    # 检测第一张图片的码区域（假设所有图片的码位置相同）
    regions = detect_code_regions(image_paths[0])
    
    if not regions:
        print("未检测到 SN 码区域")
        return None
    
    # 以第一张图片为基础
    result_img = images[0].copy()
    
    # 对每个区域，从所有图片中选择质量最好的
    for (x1, y1, x2, y2, code_type) in regions:
        best_score = -1
        best_region = None
        
        for img in images:
            region = img[y1:y2, x1:x2]
            gray_region = cv2.cvtColor(region, cv2.COLOR_BGR2GRAY)
            
            # 计算该区域的质量分数
            # 对于电镀码：梯度方差越大越好
            # 对于印刷码：清晰度越高越好
            if code_type == 'engraved':
                grad_x = cv2.Sobel(gray_region, cv2.CV_64F, 1, 0)
                grad_y = cv2.Sobel(gray_region, cv2.CV_64F, 0, 1)
                score = np.sqrt(grad_x**2 + grad_y**2).var()
            else:
                score = cv2.Laplacian(gray_region, cv2.CV_64F).var()
            
            if score > best_score:
                best_score = score
                best_region = region
        
        # 替换该区域
        if best_region is not None:
            result_img[y1:y2, x1:x2] = best_region
    
    cv2.imwrite(output_path, result_img)
    return result_img


if __name__ == "__main__":
    # 测试：融合连拍序列
    burst_images = [
        "../dataset/raw/device1_burst_01.jpg",
        "../dataset/raw/device1_burst_02.jpg",
        "../dataset/raw/device1_burst_03.jpg",
        "../dataset/raw/device1_burst_04.jpg",
        "../dataset/raw/device1_burst_05.jpg",
    ]
    
    fuse_dual_code(
        burst_images,
        "../dataset/fused/device1_fused.jpg"
    )
    
    print("合成完成，请查看 device1_fused.jpg")