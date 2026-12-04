import cv2
import numpy as np
import os
import csv

def analyze_image(image_path, sn_bbox=None):
    """
    分析单张图片的基础质量指标
    
    参数:
        image_path: 图片路径
        sn_bbox: SN区域坐标 (x, y, w, h)，如果不提供则分析全图
    
    返回:
        包含质量指标的字典
    """
    # 读取图片
    image = cv2.imread(image_path)
    if image is None:
        raise ValueError(f"无法读取图片: {image_path}")
    
    # 如果指定了SN区域，就只分析那个区域
    if sn_bbox is not None:
        x, y, w, h = sn_bbox
        roi = image[y:y+h, x:x+w]
        working_img = roi
    else:
        working_img = image
    
    # 转换颜色空间
    gray = cv2.cvtColor(working_img, cv2.COLOR_BGR2GRAY)
    hsv = cv2.cvtColor(working_img, cv2.COLOR_BGR2HSV)
    
    # 1. 清晰度：使用 Laplacian 方差
    # 值越大越清晰，通常 > 100 认为清晰
    blur_score = cv2.Laplacian(gray, cv2.CV_64F).var()
    
    # 2. 过曝：亮度 > 245 的像素比例
    # 比例越高越可能过曝
    overexposed_ratio = float(np.mean(gray > 245))
    
    # 3. 高光（反光候选）：亮度高且饱和度低的像素
    brightness = hsv[:, :, 2]
    saturation = hsv[:, :, 1]
    highlight_mask = (brightness > 240) & (saturation < 45)
    highlight_ratio = float(np.mean(highlight_mask))
    
    # 4. 平均亮度
    avg_brightness = float(np.mean(gray))
    
    return {
        "image_path": image_path,
        "blur_score": float(blur_score),
        "overexposed_ratio": overexposed_ratio,
        "highlight_ratio": highlight_ratio,
        "avg_brightness": avg_brightness,
    }


def batch_analyze(input_dir, output_csv):
    """
    批量分析文件夹中的所有图片
    
    参数:
        input_dir: 图片文件夹路径
        output_csv: 输出CSV文件路径
    """
    results = []
    
    # 遍历文件夹中的所有图片
    for filename in os.listdir(input_dir):
        if not filename.lower().endswith(('.jpg', '.jpeg', '.png')):
            continue
        
        image_path = os.path.join(input_dir, filename)
        
        try:
            result = analyze_image(image_path)
            result['filename'] = filename
            results.append(result)
            print(f"✓ 分析完成: {filename}")
        except Exception as e:
            print(f"✗ 分析失败: {filename}, 错误: {e}")
    
    # 保存结果到CSV
    if results:
        with open(output_csv, 'w', newline='', encoding='utf-8') as f:
            writer = csv.DictWriter(f, fieldnames=['filename', 'blur_score', 
                                                   'overexposed_ratio', 'highlight_ratio', 
                                                   'avg_brightness'])
            writer.writeheader()
            writer.writerows(results)
        
        print(f"\n分析完成！结果已保存到: {output_csv}")
        print(f"共分析 {len(results)} 张图片")
    else:
        print("没有找到可分析的图片")


if __name__ == "__main__":
    # 测试：分析 dataset/raw 文件夹中的所有图片
    batch_analyze("../dataset/raw", "../dataset/results/quality_analysis.csv")