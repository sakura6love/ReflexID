from paddleocr import PaddleOCR
import csv
import os

# 初始化 OCR（只需要初始化一次）
# use_angle_cls=True 表示支持文字方向检测
# lang='en' 表示使用英文模型，如果SN包含中文可以改成 'ch'
ocr = PaddleOCR(use_angle_cls=True, lang='en')


def recognize_sn(image_path):
    """
    识别图片中的 SN 字符串
    
    返回:
        recognized_text: 识别到的完整文本
        avg_confidence: 平均置信度
        all_texts: 所有识别到的文本块列表
    """
    result = ocr.ocr(image_path, cls=True)
    
    texts = []
    confidences = []
    
    # 遍历识别结果
    if result and result[0]:
        for line in result[0]:
            text = line[1][0]  # 识别到的文字
            confidence = line[1][1]  # 置信度
            texts.append(text)
            confidences.append(confidence)
    
    # 拼接所有文本，去掉空格
    full_text = "".join(texts).replace(" ", "")
    avg_conf = sum(confidences) / len(confidences) if confidences else 0.0
    
    return full_text, avg_conf, texts


def batch_ocr(image_dir, label_csv_path, output_csv_path):
    """
    批量识别图片，并与真实SN对比
    
    参数:
        image_dir: 图片文件夹
        label_csv_path: 标签文件（包含真实SN）
        output_csv_path: 输出结果文件
    """
    # 读取标签
    labels = {}
    with open(label_csv_path, 'r', encoding='utf-8') as f:
        reader = csv.DictReader(f)
        for row in reader:
            labels[row['filename']] = row['true_sn'].strip()
    
    results = []
    correct_count = 0
    total = 0
    
    print("开始OCR识别...\n")
    
    for filename, true_sn in labels.items():
        img_path = os.path.join(image_dir, filename)
        
        if not os.path.exists(img_path):
            print(f"✗ 文件不存在: {filename}")
            continue
        
        try:
            recognized, avg_conf, texts = recognize_sn(img_path)
            
            # 简单比较：忽略大小写和常见分隔符
            recognized_clean = recognized.upper().replace("-", "").replace(":", "").replace(" ", "")
            true_clean = true_sn.upper().replace("-", "").replace(":", "").replace(" ", "")
            
            is_correct = recognized_clean == true_clean
            
            if is_correct:
                correct_count += 1
                status = "✓"
            else:
                status = "✗"
            
            total += 1
            
            results.append({
                "filename": filename,
                "true_sn": true_sn,
                "recognized_sn": recognized,
                "avg_confidence": round(avg_conf, 4),
                "is_correct": is_correct
            })
            
            print(f"{status} {filename}: {true_sn} -> {recognized} (置信度: {avg_conf:.2f})")
            
        except Exception as e:
            print(f"✗ 识别失败: {filename}, 错误: {e}")
    
    # 保存结果
    with open(output_csv_path, 'w', newline='', encoding='utf-8') as f:
        writer = csv.DictWriter(f, fieldnames=["filename", "true_sn", "recognized_sn", 
                                                "avg_confidence", "is_correct"])
        writer.writeheader()
        writer.writerows(results)
    
    # 输出统计
    accuracy = correct_count / total if total > 0 else 0.0
    print(f"\n{'='*50}")
    print(f"总测试数: {total}")
    print(f"完全正确: {correct_count}")
    print(f"完整匹配率: {accuracy:.2%}")
    print(f"结果已保存到: {output_csv_path}")
    
    return results, accuracy


if __name__ == "__main__":
    batch_ocr(
        "../dataset/raw",
        "../dataset/labels.csv",
        "../dataset/results/ocr_baseline.csv"
    )