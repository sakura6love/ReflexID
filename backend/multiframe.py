import csv
from collections import Counter
import Levenshtein  # 需要安装: pip install python-Levenshtein


def align_and_vote(sn_list, quality_scores):
    """
    对多个SN识别结果进行字符级对齐和加权投票
    
    参数:
        sn_list: 多个SN字符串列表，如 ['C8I75A1X', 'C8175A1X', 'C8I75A1X']
        quality_scores: 对应每个SN的图像质量分数，如 [250.5, 180.2, 220.8]
    
    返回:
        融合后的SN字符串和每个位置的置信度
    """
    if not sn_list:
        return "", []
    
    # 如果只有一个结果，直接返回
    if len(sn_list) == 1:
        return sn_list[0], [1.0] * len(sn_list[0])
    
    # 1. 找到最长的字符串作为参考长度
    max_len = max(len(sn) for sn in sn_list)
    
    # 2. 归一化质量分数（转换为权重）
    total_quality = sum(quality_scores)
    weights = [q / total_quality for q in quality_scores]
    
    # 3. 对每个位置进行加权投票
    final_sn = []
    confidences = []
    
    for pos in range(max_len):
        # 收集该位置上所有的字符和对应权重
        char_votes = {}
        
        for sn, weight in zip(sn_list, weights):
            if pos < len(sn):
                char = sn[pos]
                char_votes[char] = char_votes.get(char, 0) + weight
        
        # 选择权重最高的字符
        if char_votes:
            best_char = max(char_votes, key=char_votes.get)
            confidence = char_votes[best_char]
            final_sn.append(best_char)
            confidences.append(confidence)
        else:
            # 如果该位置没有任何字符，跳过
            continue
    
    return "".join(final_sn), confidences


def identify_uncertain_positions(confidences, threshold=0.6):
    """
    识别不确定的字符位置
    
    参数:
        confidences: 每个位置的置信度列表
        threshold: 置信度阈值，低于此值认为不确定
    
    返回:
        不确定位置的索引列表
    """
    uncertain = []
    for i, conf in enumerate(confidences):
        if conf < threshold:
            uncertain.append(i + 1)  # 位置从1开始计数
    return uncertain


def multiframe_fusion_demo():
    """
    演示多帧融合流程
    """
    print("=" * 60)
    print("多帧SN融合演示")
    print("=" * 60)
    
    # 模拟3张照片的识别结果
    sn_results = [
        "C8I75A1X",
        "C8175A1X",
        "C8I75A1X"
    ]
    
    # 对应的图像质量分数（来自quality.py的blur_score）
    quality_scores = [250.5, 180.2, 220.8]
    
    print("\n输入:")
    for i, (sn, quality) in enumerate(zip(sn_results, quality_scores), 1):
        print(f"  照片{i}: {sn} (质量分数: {quality:.1f})")
    
    # 执行融合
    final_sn, confidences = align_and_vote(sn_results, quality_scores)
    
    print(f"\n融合结果: {final_sn}")
    print("\n每个字符的置信度:")
    for i, (char, conf) in enumerate(zip(final_sn, confidences), 1):
        print(f"  位置{i} '{char}': {conf:.2f}")
    
    # 识别不确定位置
    uncertain = identify_uncertain_positions(confidences, threshold=0.6)
    
    if uncertain:
        print(f"\n⚠️  不确定位置: {uncertain}")
        print(f"   建议: 请对第 {', '.join(map(str, uncertain))} 位字符进行补拍")
    else:
        print("\n✓ 所有字符置信度足够，识别完成")


if __name__ == "__main__":
    # 安装依赖
    try:
        import Levenshtein
    except ImportError:
        print("正在安装依赖...")
        import os
        os.system("pip install python-Levenshtein")
        import Levenshtein
    
    multiframe_fusion_demo()