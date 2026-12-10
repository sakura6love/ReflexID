import cv2
import numpy as np
import os

def generate_printed_sn(width=800, height=200, sn_text="C8I75A1XYZ"):
    """
    生成印刷标签风格的 SN 码图片
    特征：白底黑字，高对比度
    """
    # 创建白色背景
    img = np.ones((height, width, 3), dtype=np.uint8) * 255
    
    # 添加文字
    font = cv2.FONT_HERSHEY_SIMPLEX
    font_scale = 2.0
    thickness = 3
    
    # 计算文字大小以居中
    text_size = cv2.getTextSize(sn_text, font, font_scale, thickness)[0]
    text_x = (width - text_size[0]) // 2
    text_y = (height + text_size[1]) // 2
    
    # 绘制黑色文字
    cv2.putText(img, sn_text, (text_x, text_y), font, font_scale, (0, 0, 0), thickness)
    
    return img


def generate_engraved_sn(width=800, height=200, sn_text="C8I75A1XYZ", contrast_level=0.05):
    """
    生成电镀/雕刻风格的 SN 码图片
    特征：低对比度，金属质感
    
    参数:
        contrast_level: 对比度水平 (0.01-0.1)，越低越难识别
    """
    # 创建灰色金属背景（模拟金属表面）
    base_color = 180  # 金属灰
    img = np.ones((height, width, 3), dtype=np.uint8) * base_color
    
    # 添加金属纹理
    noise = np.random.randint(-10, 10, (height, width, 3), dtype=np.int16)
    img = np.clip(img.astype(np.int16) + noise, 0, 255).astype(np.uint8)
    
    # 添加文字（非常微弱的对比度）
    font = cv2.FONT_HERSHEY_SIMPLEX
    font_scale = 2.0
    thickness = 3
    
    text_size = cv2.getTextSize(sn_text, font, font_scale, thickness)[0]
    text_x = (width - text_size[0]) // 2
    text_y = (height + text_size[1]) // 2
    
    # 计算文字颜色（只比背景稍微暗一点）
    text_color = int(base_color - base_color * contrast_level)
    
    # 绘制文字
    cv2.putText(img, sn_text, (text_x, text_y), font, font_scale, 
                (text_color, text_color, text_color), thickness)
    
    return img


def generate_dual_code_scene(sn_text="C8I75A1XYZ", expose_for="printed"):
    """
    生成包含双码的场景图
    
    参数:
        expose_for: "printed" 或 "engraved"，决定曝光优先哪个
    """
    # 创建画布
    canvas_height = 600
    canvas_width = 800
    canvas = np.ones((canvas_height, canvas_width, 3), dtype=np.uint8) * 150
    
    # 生成印刷码
    printed = generate_printed_sn(400, 100, sn_text)
    
    # 生成电镀码
    engraved = generate_engraved_sn(400, 100, sn_text, contrast_level=0.05)
    
    # 根据曝光设置调整亮度
    if expose_for == "printed":
        # 曝光适合印刷码：印刷码正常，电镀码几乎不可见
        printed = printed  # 保持原样
        engraved = cv2.convertScaleAbs(engraved, alpha=1.3, beta=40)  # 变亮，降低对比度
    elif expose_for == "engraved":
        # 曝光适合电镀码：电镀码可见，印刷码过曝
        printed = cv2.convertScaleAbs(printed, alpha=1.5, beta=80)  # 过曝
        engraved = engraved  # 保持原样
    else:  # auto
        # 自动曝光：都不理想
        printed = cv2.convertScaleAbs(printed, alpha=1.1, beta=20)
        engraved = cv2.convertScaleAbs(engraved, alpha=1.1, beta=20)
    
    # 放置到画布上
    # 印刷码在上方
    y1 = 100
    x1 = (canvas_width - printed.shape[1]) // 2
    canvas[y1:y1+printed.shape[0], x1:x1+printed.shape[1]] = printed
    
    # 电镀码在下方
    y2 = 400
    x2 = (canvas_width - engraved.shape[1]) // 2
    canvas[y2:y2+engraved.shape[0], x2:x2+engraved.shape[1]] = engraved
    
    return canvas


def generate_test_dataset(output_dir="../dataset/synthetic"):
    """
    生成完整的测试数据集
    """
    os.makedirs(output_dir, exist_ok=True)
    
    test_sn_list = [
        "C8I75A1XYZ",
        "S2419HGF",
        "F17QH3J9Q",
        "MP1234ABCD",
        "X9876ZYW54"
    ]
    
    print("正在生成合成测试图...")
    print("="*60)
    
    for sn in test_sn_list:
        # 1. 单独的印刷码（容易识别）
        img = generate_printed_sn(sn_text=sn)
        filename = f"{sn}_printed_only.jpg"
        cv2.imwrite(os.path.join(output_dir, filename), img)
        print(f"✓ {filename}")
        
        # 2. 单独的电镀码（不同对比度级别）
        for level, name in [(0.03, "hard"), (0.05, "normal"), (0.08, "easy")]:
            img = generate_engraved_sn(sn_text=sn, contrast_level=level)
            filename = f"{sn}_engraved_{name}.jpg"
            cv2.imwrite(os.path.join(output_dir, filename), img)
            print(f"✓ {filename}")
        
        # 3. 双码同框（不同曝光）
        for expose in ["printed", "engraved", "auto"]:
            img = generate_dual_code_scene(sn_text=sn, expose_for=expose)
            filename = f"{sn}_dual_expose_{expose}.jpg"
            cv2.imwrite(os.path.join(output_dir, filename), img)
            print(f"✓ {filename}")
    
    print("="*60)
    print(f"生成完成！共 {len(test_sn_list) * 7} 张测试图")
    print(f"保存位置: {output_dir}")
    
    # 生成标注文件
    import csv
    annotations = []
    for sn in test_sn_list:
        # 印刷码
        annotations.append({
            'filename': f"{sn}_printed_only.jpg",
            'true_sn': sn,
            'photo_type': 'printed_only',
            'has_engraved_sn': 'no',
            'has_printed_sn': 'yes'
        })
        
        # 电镀码
        for name in ["hard", "normal", "easy"]:
            annotations.append({
                'filename': f"{sn}_engraved_{name}.jpg",
                'true_sn': sn,
                'photo_type': 'engraved_only',
                'has_engraved_sn': 'yes',
                'has_printed_sn': 'no'
            })
        
        # 双码
        for expose in ["printed", "engraved", "auto"]:
            annotations.append({
                'filename': f"{sn}_dual_expose_{expose}.jpg",
                'true_sn': sn,
                'photo_type': 'dual_code',
                'has_engraved_sn': 'yes',
                'has_printed_sn': 'yes'
            })
    
    csv_path = os.path.join(output_dir, "annotations.csv")
    with open(csv_path, 'w', newline='', encoding='utf-8') as f:
        writer = csv.DictWriter(f, fieldnames=annotations[0].keys())
        writer.writeheader()
        writer.writerows(annotations)
    
    print(f"标注文件已生成: {csv_path}")


if __name__ == "__main__":
    generate_test_dataset()
    
    print("\n请用图片查看器查看生成的图片，观察：")
    print("1. 印刷码是否清晰可见")
    print("2. 电镀码是否对比度很低")
    print("3. 双码同框是否存在曝光矛盾")