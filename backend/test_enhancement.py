from ocr_baseline import test_baseline_ocr
from engraved_enhancer import batch_enhance

# 步骤 1：批量增强所有电镀码照片
print("正在批量增强电镀码照片...")
batch_enhance(
    "../dataset/raw",
    "../dataset/enhanced",
    "../dataset/annotations.csv"
)

# 步骤 2：对增强后的照片跑 OCR
print("\n正在测试增强后的识别率...")

# 创建临时标注文件（指向增强后的照片）
import csv
import os

with open("../dataset/annotations.csv", 'r', encoding='utf-8') as f:
    reader = csv.DictReader(f)
    annotations = list(reader)

enhanced_annotations = []
for ann in annotations:
    if ann['has_engraved_sn'] == 'yes':
        new_ann = ann.copy()
        new_ann['filename'] = ann['filename'].replace('.jpg', '_enhanced.jpg')
        enhanced_annotations.append(new_ann)

with open("../dataset/annotations_enhanced.csv", 'w', newline='', encoding='utf-8') as f:
    writer = csv.DictWriter(f, fieldnames=annotations[0].keys())
    writer.writeheader()
    writer.writerows(enhanced_annotations)

# 测试 OCR
results, stats = test_baseline_ocr(
    "../dataset/annotations_enhanced.csv",
    "../dataset/enhanced",
    "../dataset/results/enhanced_ocr.csv"
)

print("\n对比结果：")
print("原始照片电镀码识别率: 24.0%")  # 替换成你实际的数据
print(f"增强后电镀码识别率: {stats['engraved_only']['success'] / stats['engraved_only']['total']:.1%}")