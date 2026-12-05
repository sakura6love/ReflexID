import csv
import os
from paddleocr import PaddleOCR

ocr = PaddleOCR(use_angle_cls=True, lang='en')

def test_baseline_ocr(annotations_csv, raw_dir, output_csv):
    """
    测试 PaddleOCR 基线识别率
    """
    # 读取标注
    with open(annotations_csv, 'r', encoding='utf-8') as f:
        reader = csv.DictReader(f)
        annotations = list(reader)
    
    results = []
    stats = {
        'engraved_only': {'total': 0, 'success': 0},
        'printed_only': {'total': 0, 'success': 0},
        'dual_code': {'total': 0, 'success': 0}
    }
    
    for ann in annotations:
        img_path = os.path.join(raw_dir, ann['filename'])
        if not os.path.exists(img_path):
            continue
        
        true_sn = ann['true_sn'].upper().replace('-', '').replace(' ', '')
        photo_type = ann['photo_type']
        
        # OCR 识别
        try:
            result = ocr.ocr(img_path, cls=True)
            texts = []
            if result and result[0]:
                for line in result[0]:
                    texts.append(line[1][0])
            
            recognized = "".join(texts).upper().replace('-', '').replace(' ', '')
            
            # 判断是否包含真实 SN（部分匹配也算）
            is_success = true_sn in recognized or recognized in true_sn
            
            # 完全匹配
            is_exact = recognized == true_sn
            
        except Exception as e:
            recognized = ""
            is_success = False
            is_exact = False
        
        # 统计
        stats[photo_type]['total'] += 1
        if is_success:
            stats[photo_type]['success'] += 1
        
        results.append({
            'filename': ann['filename'],
            'photo_type': photo_type,
            'condition': ann['condition'],
            'true_sn': ann['true_sn'],
            'recognized': recognized,
            'is_success': is_success,
            'is_exact': is_exact
        })
    
    # 保存结果
    with open(output_csv, 'w', newline='', encoding='utf-8') as f:
        writer = csv.DictWriter(f, fieldnames=results[0].keys())
        writer.writeheader()
        writer.writerows(results)
    
    # 输出统计
    print("\n" + "="*60)
    print("PaddleOCR 基线识别率")
    print("="*60)
    for photo_type, stat in stats.items():
        rate = stat['success'] / stat['total'] if stat['total'] > 0 else 0
        print(f"{photo_type:20s}: {stat['success']:3d}/{stat['total']:3d} = {rate:.1%}")
    
    return results, stats

if __name__ == "__main__":
    test_baseline_ocr(
        "../dataset/annotations.csv",
        "../dataset/raw",
        "../dataset/results/baseline_ocr.csv"
    )