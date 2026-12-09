#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""FCB 成交诊断 · 评分引擎与回归测试

零依赖（只用标准库）。两件事：

1. 给一段文案打分（给技能用，保证同一段文案每次得到同一个分）
2. 跑黄金测试集回归（改规则前后对比，看排序有没有被改坏）

用法：
    python score.py --text "文案……" --price 299 --region 河南 --level county \\
                    --category 电竞耳机 --platform douyin --json

    python score.py --golden data/golden.json --report
"""

import argparse
import json
import re
import sys
from pathlib import Path

# ---------------------------------------------------------------- 地区购买力
# 国家统计局 2024 年居民人均可支配收入，折算月购买力
PROVINCE_MONTHLY = {
    "上海": 7364, "北京": 7118, "浙江": 5584, "江苏": 4618, "天津": 4465,
    "广东": 4290, "福建": 3988, "山东": 3506, "内蒙古": 3340, "辽宁": 3320,
    "重庆": 3309, "湖南": 3140, "湖北": 3079, "安徽": 3065, "江西": 3001,
    "海南": 2902, "河北": 2889, "四川": 2860, "陕西": 2825, "宁夏": 2780,
    "山西": 2703, "河南": 2629, "西藏": 2613, "吉林": 2610, "黑龙江": 2606,
    "广西": 2594, "新疆": 2575, "青海": 2510, "云南": 2494, "贵州": 2380,
    "甘肃": 2218, "全国": 3443,
}
LEVEL_COEF = {"city": 1.20, "county": 0.85, "rural": 0.62}

# ---------------------------------------------------------------- 品类基线
# (正则, 倾向: -1 理性 / 0 中性 / 1 感性, 名称)
CATEGORY = [
    (r"光瓶|自饮白酒|散酒", 1, "光瓶白酒"),
    (r"商务宴请|宴请白酒|招待酒", 1, "商务宴请白酒"),
    (r"收藏酒|老酒|年份酒", -1, "收藏白酒"),
    (r"白酒|黄酒|米酒|烧酒", 1, "白酒"),
    (r"茶叶|茶礼|普洱|龙井|毛尖", 1, "茶叶"),
    (r"精酿|啤酒", 1, "精酿啤酒"),
    (r"驱虫|疫苗|宠物医|宠物药|兽药|处方", -1, "宠物医疗"),
    (r"耳机|键盘|鼠标|显示器|显卡|主机|笔记本|手机|相机|音箱|外设|电竞|数码|平板|充电|硬盘|路由|机械键盘", -1, "数码 3C"),
    (r"全屋定制|衣柜|橱柜|家具|门窗|瓷砖|地板|吊顶|家装|装修|水电|建材", -1, "家装家居"),
    (r"冰箱|洗衣机|空调|电视|家电|设备|机床|工具|汽车|摩托|电动|工程", -1, "耐用品 / 设备"),
    (r"软件|系统|课程|培训|保险|医疗|服务|咨询|设计费|加盟|招商", -1, "服务 / 无形产品"),
    (r"礼盒|喜糖|婚庆|婚纱|月饼|年货|伴手|走亲戚", 1, "礼赠场合"),
    (r"口红|面膜|护肤|香水|女装|男装|服饰|鞋|珠宝|项链|手表|包|眼镜|助听器", 1, "美饰 / 穿戴"),
    (r"零食|奶茶|咖啡|饮料|甜品|蛋糕|烧烤|小吃|宠物|水果|生鲜", 1, "快消享受"),
    (r"大米|粮油|纸巾|洗衣液|日化|母婴|奶粉|尿裤|五金|文具|轴承", 0, "日用品 / 生产资料"),
]

# 涉及健康与安全的产品：价格再低也是重决策
RISK_CAT = re.compile(r"药|疫苗|驱虫|医|保健|婴儿|奶粉|尿裤|辅食|安全座椅|刹车|燃气|电器|儿童")

# 场景标签：说不清客群时勾选
SCENE = {
    "self":     ("自用",     -1),
    "gift":     ("送礼",      2),
    "banquet":  ("宴请招待",  2),
    "biz":      ("商务往来",  2),
    "family":   ("家庭共用",  0),
    "student":  ("学生党",   -1),
    "mom":      ("宝妈",      0),
    "office":   ("上班族",   -1),
    "b2b":      ("企业采购", -2),
    "live":     ("直播冲动",  1),
    "repurchase": ("复购囤货", -1),
    "collect":  ("收藏投资", -2),
    "sport":    ("户外运动", -1),
    "gaming":   ("电竞游戏", -2),
    "wedding":  ("婚礼婚庆",  2),
    "festival": ("节日年货",  2),
}

# 平台：影响 path 维度的判法
PLATFORM = {
    "douyin":    {"name": "抖音",     "hook_strict": True,  "slow_ok": False, "params_first_ok": True},
    "shipinhao": {"name": "视频号",   "hook_strict": False, "slow_ok": True,  "params_first_ok": False},
    "xiaohongshu": {"name": "小红书", "hook_strict": True,  "slow_ok": True,  "params_first_ok": False},
    "moments":   {"name": "朋友圈",   "hook_strict": False, "slow_ok": True,  "params_first_ok": False},
    "ecom":      {"name": "详情页",   "hook_strict": False, "slow_ok": True,  "params_first_ok": True},
    "offline":   {"name": "线下物料", "hook_strict": False, "slow_ok": True,  "params_first_ok": True},
}

DIMS = [
    ("chain", "决策链匹配", 25),
    ("structure", "诉求结构", 20),
    ("path", "说服路径", 15),
    ("anchor", "价值锚定", 15),
    ("memory", "记忆差异", 15),
    ("action", "成交动作", 10),
]

RE = {
    "param": re.compile(r"参数|规格|工艺|材质|成分|年份|度数|配置|功率|纯粮|固态|配方|克重|含量|延迟|动圈|单元|腔体|阻抗|灵敏度|降噪|蓝牙|分辨率|刷新|续航|电池|容量|接口|芯片|算力|瓦|毫安|帧|色域|亮度|转速|扭矩|跑分|轴承|内径|外径|公差|充绒|尺寸|型号|板材|厚度|体重|平方|平米|剂量|甜度|批次|场次|课时|保额|保期|赔付|免赔"),
    # 硬参数：数字必须和参数名贴身出现。「续航久」不算，「续航 52 公里」才算。
    "hard_param": re.compile(
        r"(\d[^\d，。、；]{0,10}(延迟|续航|克重|容量|功率|公差|内径|外径|充绒|含量|公里|小时|分钟|年份|度|mm|kg|ml|dB|ms|μm|Hz|kN|℃|公斤|升|米|寸|匹|平))"
        r"|((延迟|续航|克重|容量|功率|公差|内径|外径|充绒|含量|动圈|单元)[^\d，。、；]{0,8}\d)"),
    "scene": re.compile(r"宴请|送礼|场合|聚会|家里|办公室|餐桌上|接待|出门|上班|过节|婚礼|招待|走亲戚|串门|拜年|回门|拎|摆上|开黑|打游戏|通勤|健身|宿舍|出差|产线|车间|送长辈|送领导|送客户|待客|宴席|聚餐|年夜饭|生日|满月|升学|乔迁|待客|新房|装修完|换季"),
    "face": re.compile(r"面子|体面|档次|身份|排面|拿得出手|不掉价|有面|没糊弄|看出来你不懂|被嫌弃|嫌便宜"),
    "evidence": re.compile(r"检测|报告|认证|实测|案例|复购|批次|批号|证书|专利|溯源|用户|数据|标准|第三方|测试|评测|退|保|资质|发票|账期|验厂|合同|写进|承诺|可查|能查|官网|字号|兽药字|备案|学生|学员|人次|服务过|做了.{0,3}年"),
    "benefit": re.compile(r"省|不用|免得|避免|不用担心|减少|提升|多赚|省下|不怕|省钱|不影响|少走|少停|不用你|不另收|不加钱|不停"),
    "anchor": re.compile(r"相当于|折合|一顿|原价|同类.{0,8}(只能|也就)|比.{0,8}(便宜|划算)|比.{0,10}(严|准|高|多|省|快|低|松)|不到.{0,6}(元|块)|同价位.{0,10}(只有|别家|其他|就)|每天.{0,5}(元|块|钱)|同样是.{0,10}(别家|只)|回本|个月回|别家.{0,8}报|别家.{0,6}\d|同样的钱|一样的钱|同价|同规格|别家.{0,10}(变|加钱)"),
    "cta": re.compile(r"扫码|到店|下单|回复|私信|评论|留言|点击|预约|领取|抢|加微信|加我|打电话|进店|咨询我|戳|链接|寄样|发报价|来厂|试运营|来店里|来店|试听|试驾|上门|说一声|联系我们|联系我|看样片|样片|来一趟|到店里|预约看"),
    "vague": re.compile(r"欢迎咨询|详情|了解|联系我|咨询|欢迎来电"),
    "generic": re.compile(r"品质|专业|匠心|一站式|高端|优质|诚信|传承|领先|实力|用心|精致|值得信赖|精益求精|精心|甄选|严选|正宗|良心|不二之选|首选|必备|有保障|口皆碑|热情|干净|舒适|大气|实惠|物美价廉|值得一试"),
    "selfintro": re.compile(r"^(我们|本公司|我司|公司成立|成立于|专注|作为一家)"),
    "hook": re.compile(r"^(你|为什么|别再|别|如果|\d|三年|一个|做了|花了|有没有|多少人|老板|今年|给|最怕|很多人|大多数人|劝你|千万|说过|不建议|新手|第一次|换|买|这|现在)"),
    "sensory": re.compile(r"口感|好吃|香|爽|尝|试|现做|甜|脆|顺口|绵柔|颜值|泡开|嚼|香得|透的|好喝"),
    "concrete": re.compile(r"一眼|就知道|不用问|拿出去|拎|摆上|随手|看得见|摸得着|立刻|马上|看不上|骑一圈|站一天"),
    "contrast": re.compile(r"买不到|没糊弄|别人不会|不掉价|不会被人|比.{0,6}(贵|便宜|强)|只有.{0,8}(两款|几款|一款|这一)|别家.{0,14}(变|加钱|一张)|最后都是|听着便宜"),
    "risk": re.compile(r"七天|无理由|假一赔十|包退|质保|保修|不满意|退货|退|保价|试用|先试|不用你钱|不用买|可不买"),
    "b2b": re.compile(r"卖不动|动销|压货|回款|拿货|走量|毛利|进货|出货|产线|车间"),
}

FEEL_WORDS = ["宴请", "送礼", "面子", "体面", "场合", "身份", "档次", "排面", "包装",
              "颜值", "仪式感", "聚会", "招待", "领导", "客户", "亲戚", "拿得出手", "有面",
              "宴", "礼盒", "伴手"]
RATIO_WORDS = ["参数", "规格", "质保", "耐用", "效率", "成本", "省", "对比", "检测",
               "认证", "功率", "材质", "成分", "纯粮", "工艺", "年份", "数据", "标准",
               "配置", "含量", "回本", "毛利"]
B2B_WORDS = ["采购", "招标", "设备", "工程", "批量", "供应商", "厂家", "单位", "验收",
             "车间", "项目", "方案", "报价单", "进价", "动销"]

# 行业禁忌：某些品类说某类话，会直接把信任打掉
# (适用品类, 禁区表达, 说明, 扣分)
TABOO = [
    (r"殡葬|寿衣|骨灰|白事", r"实惠|性价比|优惠|打折|秒杀|促销|买赠", "殡葬不能讲性价比和优惠", -10),
    (r"殡葬|寿衣|骨灰|白事", r"高端大气|尊享|奢华", "殡葬讲排场会显得在推销", -5),
    (r"婚庆|婚纱|婚礼", r"性价比|实惠|便宜|打折", "婚庆讲便宜等于说你不重视这事", -6),
    (r"母婴|奶粉|尿裤|辅食", r"性价比|划算|促销|买赠", "母婴不谈便宜，谈安全", -6),
    (r"医疗|医美|诊所|牙科", r"治愈|根治|保证好|永不复发|一次见效", "医疗效果承诺，违法", -12),
    (r"保健|保健品|驼奶|五黑粉|营养粉", r"降三高|降糖|补肾|改善睡眠|治疗|调理", "保健食品宣称疗效，违法", -12),
    (r"白酒|黄酒|烧酒", r"养生|不上头|不伤身|护肝|保健", "酒类做健康暗示，违法", -10),
    (r"教培|培训|课程|专升本|考研", r"包过|保过|必过|命题人|内部渠道", "教育保证性承诺，违法", -10),
    (r"保险|理财|基金|加盟|招商", r"稳赚|保本|必赚|包回本|零风险", "金融与招商不能承诺收益", -10),
    (r"宠物", r"性价比|实惠|便宜", "宠物主不为省这点钱换风险", -4),
]

# 广告法第九条：绝对化用语。
# 只进 flags、不减分——合规不属于话术分数，
# 但一条都不报，会让「法律风险」这一块变成摆设。
EXTREME = re.compile(
    r"最(好|佳|具|爱|优|先进|新|高|低|便宜|实惠|专业|权威|时尚|流行|受欢迎)"
    r"|第一品牌|销量第一|排名第一|行业第一|销量冠军|领导品牌|领先上市"
    r"|首个|首家|首选|首推"
    r"|国家级|世界级|最高级|顶级|顶尖|极致|极品|终极|王牌|万能"
    r"|百分百|100%|绝对|彻底|完美|史无前例|空前绝后|前无古人|独一无二|绝无仅有"
    r"|特供|专供|国宴|钓鱼台"
)

# 独家系单独判：「唯一」会误伤「唯一标识」「唯一编号」这类普通表述
EXCLUSIVE = re.compile(r"唯一|独家|独有|仅此一家")

# 中文数量词：引擎早期版本只认阿拉伯数字，「三罐」「七天」全漏
NUM_CN = re.compile(
    r"(\d|[一二三四五六七八九十两百千万]{1,3}"
    r"(瓶|盒|袋|件|套|年|天|个月|斤|元|块|人|次|倍|层|代|款|份|样|罐|支|家|条|张|位|名|小时|分钟))")


def clamp(v, lo, hi):
    return max(lo, min(hi, v))


def parse_price(s):
    """价格或价格带。返回 (low, high)；单值返回 (v, v)；无效返回 None。

    商品类物料必须给价，价格带也算（25-45 / 25~45 / 25到45 / 25—45）。
    拿不到价一律返回 None，由 diagnose 拒绝出分——不许按 0 元推测。
    """
    if s is None or s == "":
        return None
    if isinstance(s, (int, float)):
        v = float(s)
        return (v, v) if v > 0 else None
    txt = str(s).replace(" ", "").replace("，", "-").replace(",", "-")
    m = re.search(r"(\d+(?:\.\d+)?)(?:-|~|—|–|到|至)(\d+(?:\.\d+)?)", txt)
    if m:
        a, b = float(m.group(1)), float(m.group(2))
        a, b = min(a, b), max(a, b)
        return (a, b) if b > 0 else None
    m = re.search(r"(\d+(?:\.\d+)?)", txt)
    if m:
        v = float(m.group(1))
        return (v, v) if v > 0 else None
    return None


def month_power(region, level):
    base = PROVINCE_MONTHLY.get((region or "全国").replace("省", ""), 3443)
    return base * LEVEL_COEF.get(level or "city", 1.0)


def judge_category(product):
    for pat, base, name in CATEGORY:
        if re.search(pat, product or ""):
            return base, name
    return 0, ""


def judge_quadrant(price, region, level, product, tags, audience, platform, band=None):
    cat_feel, cat_name = judge_category(product)

    tag_feel = 0
    hit = []
    for k in (tags or []):
        if k in SCENE:
            label, f = SCENE[k]
            tag_feel += f
            hit.append(label)

    extra = sum(1 for w in FEEL_WORDS if w in (audience or ""))
    extra -= sum(1 for w in RATIO_WORDS if w in (audience or ""))
    extra -= sum(1 for w in B2B_WORDS if w in (audience or ""))

    # 渠道修正：搜索型平台天生偏理性，内容型平台偏感性
    channel = 0
    if platform == "ecom":
        channel = -2.0      # 详情页：进来就是比价
    elif platform in ("douyin", "xiaohongshu"):
        channel = -0.5      # 内容平台：刷到就买，没那么理性
    elif platform in ("offline", "moments"):
        channel = 1.0       # 熟人场

    feel_total = cat_feel * 3 + tag_feel * 1.5 + extra + channel
    feel = feel_total > 0

    power = month_power(region, level)
    high = False
    ratio = None
    # 门槛：>8% 高介入；耐用品 5% 即高介入
    thr = 0.08
    if cat_name in ("数码 3C", "耐用品 / 设备", "服务 / 无形产品"):
        thr = 0.05
    band_note = ""
    if price is not None and power > 0:
        # price 传进来的是价格带上限——上限才代表他可能真掏出去的钱
        ratio = price / power
        high = ratio >= thr
        if band and band[0] != band[1]:
            low_ratio = band[0] / power
            if low_ratio < thr <= ratio:
                band_note = (f"价格带 {band[0]:.0f}–{band[1]:.0f} 元横跨介入度阈值："
                             f"按下限算只有 {low_ratio*100:.1f}%（低介入），按上限算 {ratio*100:.1f}%（高介入）。"
                             f"取高介入，因为客户可能是照上限掏钱")

    # B 端即使单价低也是重决策：决策链长、要报批、要担责
    is_b2b = ("b2b" in (tags or [])) or bool(
        RE["b2b"].search((product or "") + " " + (audience or "")))
    forced_high = False
    forced_why = ""
    if is_b2b and not high:
        high = True
        forced_high = True
        forced_why = "B 端采购：单价不高但要报批、要担责，按高介入处理"
    elif RISK_CAT.search(product or "") and not high:
        high = True
        forced_high = True
        forced_why = "涉及健康与安全：价格再低，买错代价也重，按高介入处理"

    q = ("q1" if high else "q3") if not feel else ("q2" if high else "q4")

    reasons = []
    if ratio is not None:
        if band and band[0] != band[1]:
            reasons.append(f"价格带 {band[0]:.0f}–{band[1]:.0f} 元，按上限 {price:.0f} 元 ÷ 当地月购买力约 {power:.0f} 元 ≈ {ratio*100:.1f}%，"
                           f"{'要掂量，介入度高' if high else '随手能买，介入度低'}")
        else:
            reasons.append(f"{price:.0f} 元 ÷ 当地月购买力约 {power:.0f} 元 ≈ {ratio*100:.1f}%，"
                           f"{'要掂量，介入度高' if high else '随手能买，介入度低'}")
        if band_note:
            reasons.append(band_note)
    else:
        reasons.append("缺价格，介入度不判（商品类必须给价格或价格带）")
    if forced_high:
        reasons.append(forced_why)
    if cat_name:
        reasons.append(f"品类基线：{cat_name}，{'偏感性' if cat_feel > 0 else ('偏理性' if cat_feel < 0 else '中性')}")
    if hit:
        reasons.append(f"场景：{'、'.join(hit)}")
    if channel < 0:
        reasons.append("线上盘，客户一秒能搜同款，往理性偏一档")

    return q, high, feel, ratio, reasons, cat_name, cat_feel


def score_text(text, q, price, platform, tags=None, product="", example_fit="na"):
    t = text or ""
    n = len(t)
    head = t[:30]

    has_param_head = bool(RE["param"].search(head))
    has_scene_head = bool(RE["scene"].search(head))
    has_face = bool(RE["face"].search(t))
    has_evidence = bool(RE["evidence"].search(t))
    has_benefit = bool(RE["benefit"].search(t))
    has_anchor = bool(RE["anchor"].search(t))
    has_cta = bool(RE["cta"].search(t))
    has_vague = bool(RE["vague"].search(t))
    has_selfintro = bool(RE["selfintro"].search(head))
    has_hook = bool(RE["hook"].search(head))
    has_number = bool(NUM_CN.search(t))
    has_concrete = bool(RE["concrete"].search(t))
    has_contrast = bool(RE["contrast"].search(t))
    has_risk = bool(RE["risk"].search(t))
    has_param = bool(RE["param"].search(t))
    has_hard_param = bool(RE["hard_param"].search(t))
    hard_head = bool(RE["hard_param"].search(head))
    is_b2b = bool(RE["b2b"].search(t)) or ("b2b" in (tags or []))
    generic_hits = len(RE["generic"].findall(t))
    has_sensory = bool(RE["sensory"].search(t))

    # 广告法：绝对化用语，只报不扣
    extreme_hits = [m.group(0) for m in EXTREME.finditer(t)]
    for m in EXCLUSIVE.finditer(t):
        tail = t[m.end():m.end() + 4]
        if not re.search(r"标识|编号|序列号|卡号|代码", tail):
            extreme_hits.append(m.group(0))
    plat = PLATFORM.get(platform or "douyin", PLATFORM["douyin"])

    s = {}

    # 1 决策链
    chain = 15
    if q == "q2":
        if has_param_head:
            chain -= 9
        if has_scene_head or has_face:
            chain += 8
    elif q == "q1":
        # 立尺子必须是「数字贴身参数」，光说「续航久」不算
        if hard_head:
            chain += 8
        elif has_param_head:
            chain += 4
        if has_scene_head and not hard_head:
            chain -= 6
        if not has_param:
            chain -= 5
        if has_hard_param and has_evidence:
            chain += 2
    elif q == "q3":
        if n > 90:
            chain -= 8
        elif n <= 60:
            chain += 5
        if has_param_head:
            chain -= 4
        if generic_hits >= 3:
            chain -= 3
    else:
        if has_param or re.search(r"性价比|健康|成分", t):
            chain -= 7
            if not has_hard_param:
                # 「纯粮固态发酵」这种没有数字的工艺词，在低介入场景是纯负担
                chain -= 5
        if re.search(r"窖藏|陈酿|古法|大师|年份|传承", t):
            chain -= 3
        if has_sensory:
            chain += 8
        if generic_hits >= 2:
            chain -= 6
    if has_selfintro:
        chain -= 6

    # 行业禁忌：某些品类说某些话，直接打掉信任
    # 注意：「别家 3999 听着便宜」说的是别人便宜，不算自己踩线
    taboo_hits = []
    for pat_cat, pat_bad, why, pen in TABOO:
        if not product or not re.search(pat_cat, product):
            continue
        for m in re.finditer(pat_bad, t):
            seg = t[max(0, m.start() - 12):m.start()]
            if re.search(r"别家|同行|他们|其他家|隔壁|别人|对方", seg):
                continue
            chain += pen
            taboo_hits.append(why)
            break

    s["chain"] = clamp(chain, 0, 25)

    # 2 诉求结构
    st = 8
    if has_number:
        st += 3
    if has_evidence:
        st += 5
    if has_benefit or has_contrast:
        st += 4
    if has_scene_head or RE["scene"].search(t):
        st += 3
    if generic_hits >= 3:
        st -= 6
    if q == "q1" and not has_hard_param:
        st -= 4
    if q == "q2" and not (RE["scene"].search(t) or has_face):
        st -= 5
    # 举例同构：把例子里的变量换掉，论点还成立吗？不成立说明这个例子不是证据，只是顺口
    # 由判分人显式给 --example-fit no，脚本不猜
    if example_fit == "no":
        st -= 5
    s["structure"] = clamp(st, 0, 20)

    # 3 说服路径（平台修正）
    pa = 7
    if has_hook:
        pa += 4
    elif plat["hook_strict"]:
        pa -= 3          # 抖音、小红书：没钩子是真扣分
    if has_selfintro:
        pa -= 5
    if has_benefit or has_sensory:
        pa += 2
    if has_concrete:
        pa += 2
    if has_contrast:
        pa += 2
    if has_cta:
        pa += 3
    s["path"] = clamp(pa, 0, 15)

    # 4 价值锚定
    an = 9
    if price is not None:
        an += 2
    if has_anchor:
        an += 4
    if price is not None and price >= 300:
        m_bad = re.search(r"便宜|划算|打折|特价|性价比", t)
        if m_bad:
            seg = t[max(0, m_bad.start() - 12):m_bad.start()]
            # 「别家 3999 听着便宜」是在拆别人的台，不是说自己在打折
            if not re.search(r"别家|同行|他们|其他家|隔壁|别人|对方", seg):
                an -= 6
    if not has_number and not has_anchor:
        an -= 2
    s["anchor"] = clamp(an, 0, 15)

    # 5 记忆差异
    me = 11 - min(generic_hits * 2, 8)
    if has_number:
        me += 3
    if n < 15:
        me -= 3
    s["memory"] = clamp(me, 0, 15)

    # 6 成交动作
    # 「不满意包退」本身就是强动作引导，不能因为没有 CTA 动词就判零
    if has_cta and has_risk:
        ac = 10
    elif has_cta or has_risk:
        ac = 8
    elif has_vague:
        ac = 5
    else:
        ac = 3 if n else 0
    s["action"] = clamp(ac, 0, 10)

    flags = {
        "has_hook": has_hook, "has_cta": has_cta, "has_risk": has_risk,
        "has_evidence": has_evidence, "has_benefit": has_benefit,
        "has_anchor": has_anchor, "has_selfintro": has_selfintro,
        "has_param": has_param, "has_hard_param": has_hard_param,
        "is_b2b": is_b2b, "generic_hits": generic_hits,
        "has_concrete": has_concrete, "has_contrast": has_contrast,
        "has_scene": bool(RE["scene"].search(t)), "has_face": has_face,
        "has_sensory": has_sensory, "len": n, "example_fit": example_fit,
        "has_extreme": bool(extreme_hits),
        "extreme_hits": extreme_hits,
    }
    return s, flags


def tier_of(total):
    if total >= 90:
        return "可直接投"
    if total >= 75:
        return "局部修补"
    if total >= 60:
        return "结构性重写"
    return "方向错了"


def diagnose(text, price=None, region="全国", level="city", product="",
             tags=None, audience="", platform="douyin", example_fit="na"):
    band = parse_price(price)
    if band is None:
        # 价格是象限的锚。猜一个价，后面五维全是建立在假设上的结论。
        return {
            "error": "no_price",
            "message": ("缺价格，不出分。商品类物料必须给价格或价格带"
                        "（例：25-45、98、3000-5000）。同一张图换个价，面对的人群和判断都不一样。"),
            "quadrant": None, "quadrant_name": None, "high_involvement": None,
            "feel": None, "ratio": None, "reasons": [], "scores": None,
            "total": None, "tier": None, "price_band": None,
            "flags": {"example_fit": example_fit},
        }
    low, high_p = band
    q, high, feel, ratio, reasons, cat_name, cat_feel = judge_quadrant(
        high_p, region, level, product, tags, audience, platform, band=band)
    s, flags = score_text(text, q, high_p, platform, tags, product, example_fit)
    total = sum(s[k] for k, _, _ in DIMS)
    return {
        "quadrant": q,
        "quadrant_name": {"q1": "Q1 高介入·理性", "q2": "Q2 高介入·感性",
                          "q3": "Q3 低介入·理性", "q4": "Q4 低介入·感性"}[q],
        "high_involvement": high,
        "feel": feel,
        "ratio": round(ratio, 4) if ratio is not None else None,
        "price_band": [low, high_p],
        "reasons": reasons,
        "scores": s,
        "total": total,
        "tier": tier_of(total),
        "flags": flags,
    }


# ---------------------------------------------------------------- 回归测试

def run_golden(path):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    rows = []
    for case in data["cases"]:
        r = diagnose(
            case["text"],
            price=case.get("price"),
            region=case.get("region", "全国"),
            level=case.get("level", "city"),
            product=case.get("product", ""),
            tags=case.get("tags", []),
            audience=case.get("audience", ""),
            platform=case.get("platform", "douyin"),
            example_fit=case.get("example_fit", "na"),
        )
        want = case["expect_tier"]
        if r.get("error"):
            rows.append({"id": case["id"], "cat": case.get("category", ""),
                         "total": 0, "got": "缺价未判", "want": want, "ok": False})
            continue
        ok = r["tier"] == want
        rows.append({
            "id": case["id"],
            "cat": case.get("category", ""),
            "total": r["total"],
            "got": r["tier"],
            "want": want,
            "ok": ok,
        })

    passed = sum(1 for x in rows if x["ok"])
    total_n = len(rows)

    # 排序检验：好样本均分必须 > 中 > 差
    def avg(tier):
        xs = [x["total"] for x in rows if x["want"] == tier]
        return sum(xs) / len(xs) if xs else None

    good, mid, low = avg("可直接投"), avg("局部修补") + avg("结构性重写") if avg("局部修补") is not None and avg("结构性重写") is not None else None, avg("方向错了")

    print(f"回归测试：{passed}/{total_n} 通过（{passed/total_n*100:.0f}%）")
    print("-" * 62)
    for x in rows:
        mark = "OK " if x["ok"] else "!! "
        print(f"{mark}{x['id']:<4} {x['cat']:<12} {x['total']:>3} 分  "
              f"实际 {x['got']:<6} / 期望 {x['want']}")
    print("-" * 62)
    if good is not None:
        print(f"好样本均分：{good:.1f}")
    if low is not None:
        print(f"差样本均分：{low:.1f}")
    if good is not None and low is not None:
        gap = good - low
        print(f"区分度（好 − 差）：{gap:.1f} 分 {'✅ 成立' if gap >= 25 else '❌ 不够，好差分不开'}")
    return 0 if passed == total_n else 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--text")
    ap.add_argument("--price")
    ap.add_argument("--region", default="全国")
    ap.add_argument("--level", default="city", choices=["city", "county", "rural"])
    ap.add_argument("--product", default="")
    ap.add_argument("--tags", default="")
    ap.add_argument("--audience", default="")
    ap.add_argument("--platform", default="douyin")
    ap.add_argument("--example-fit", default="na", choices=["na", "yes", "no"],
                    help="举例同构：例子里的变量换掉后论点还成立吗（yes/no/na）")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--golden")
    ap.add_argument("--report", action="store_true")
    a = ap.parse_args()

    if a.golden:
        sys.exit(run_golden(a.golden))

    if not a.text:
        ap.print_help()
        sys.exit(2)

    tags = [x.strip() for x in a.tags.split(",") if x.strip()]
    r = diagnose(a.text, a.price, a.region, a.level, a.product, tags,
                 a.audience, a.platform, a.example_fit)

    if a.json:
        print(json.dumps(r, ensure_ascii=False, indent=2))
        sys.exit(3 if r.get("error") else 0)

    if r.get("error"):
        print(r["message"])
        sys.exit(3)

    print(f"判定：{r['quadrant_name']}　总分 {r['total']}/100　{r['tier']}")
    for why in r["reasons"]:
        print(f"  · {why}")
    print("-" * 46)
    for k, label, mx in DIMS:
        bar = "█" * round(r["scores"][k] / mx * 12)
        print(f"{label:<6}{bar:<12} {r['scores'][k]:>3}/{mx}")

    # 合规只提示，不进分。建议句自己也要过这一关。
    ex = r["flags"].get("extreme_hits") or []
    if ex:
        print("-" * 46)
        print(f"⚠ 广告法第九条：{'、'.join(dict.fromkeys(ex))}")
        print("  绝对化用语，二十万起。建议句里不许换词复活（「最好」改「极致」是同一个错）。")


if __name__ == "__main__":
    main()
