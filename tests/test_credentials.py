"""地标名录和熊猫指南：解析公告的几种版式、两份名录合并、查询。不联网。"""

import io
import zipfile

from xuanpin.credentials import _panda_entry, geo_ref, geo_search, panda_search, stars_text
from xuanpin.geo_register import _attachment, _word_rows, add_agri, announcements, firm_rows, named_in_text, plain_name, product_rows


def line(y, *cells):
    return [(x, y, text) for x, text in cells]


def test_product_table():
    page = [*line(700, (80, "序号"), (160, "产品名称"), (240, "省份"), (330, "申请人"), (470, "产地范围")),
            *line(650, (85, "1"), (150, "临猗苹果"), (238, "山西省"), (300, "临猗县果业"), (430, "东至……")), *line(636, (300, "发展中心"), (430, "西至……")),
            *line(600, (85, "1"), (91, "2"), (140, "伽师瓜"), (205, "新疆维吾尔"), (238, "自治区"), (300, "喀什地区行政公署"), (430, "南至……"))]
    assert product_rows(iter([page])) == [{"name": "临猗苹果", "province": "山西省", "holder": "临猗县果业发展中心"},
                                          {"name": "伽师瓜", "province": "新疆维吾尔自治区", "holder": "喀什地区行政公署"}]


def test_firm_table_with_a_split_heading_and_a_row_cut_by_the_page():
    one = [*line(700, (82, "序号"), (131, "地理标志产"), (143, "品名称"), (243, "企业名称"), (357, "统一社会信用代码"), (487, "备注")),
           *line(650, (95, "1"), (131, "延庆国光苹"), (155, "果"), (207, "北京五福兴农种植农民"), (219, "专业合作社"), (351, "93110229599698504E")),
           *line(94, (95, "2"), (137, "昌平草莓"), (213, "北京兴寿树峰"), (350, "93110229668445851Q"))]
    two = [*line(700, (82, "序号"), (131, "地理标志产"), (143, "品名称"), (243, "企业名称"), (357, "统一社会信用代码"), (487, "备注")),
           *line(690, (255, "种植园")), *line(650, (92, "3"), (137, "延庆葡萄"), (207, "葡萄协会"), (350, "51110119500880104N"))]
    assert firm_rows(iter([one, two])) == [("延庆国光苹果", "北京五福兴农种植农民专业合作社"), ("昌平草莓", "北京兴寿树峰种植园"), ("延庆葡萄", "葡萄协会")]


def test_word_attachment():
    cell = "<w:tc><w:p><w:r><w:t>{}</w:t></w:r></w:p></w:tc>".format
    body = "".join("<w:tr>" + "".join(cell(c) for c in cells) + "</w:tr>" for cells in (
        ("序号", "地理标志产品名称", "企业名称"), ("1", "平遥牛肉", "甲公司"), ("2", "", "乙公司")))
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as z:
        z.writestr("word/document.xml", f"<w:document><w:tbl>{body}</w:tbl></w:document>")
    assert _word_rows(data.getvalue()) == [["1", "平遥牛肉", "甲公司"], ["2", "平遥牛肉", "乙公司"]]


def test_names_in_the_text():
    text = "国家知识产权局于2025年4月1日发布第六二六号公告，对陵川连翘、和县辣椒、伽师新梅等3个产品予以初步认定，公告期满无异议。"
    assert named_in_text("关于对陵川连翘等3个产品予以地理标志产品认定的公告", text) == ["陵川连翘", "和县辣椒", "伽师新梅"]
    assert named_in_text("关于对黄骅梭子蟹和柞水木耳予以认定的公告", "") == ["黄骅梭子蟹", "柞水木耳"]


def test_index_and_links():
    page = ("<a href='/art/2025/7/21/art_1400_200737.html'>关于对陵川连翘等25个产品予以认定的公告（第637号）</a>"
            "<a href='/art/2023/8/30/art_1401_1.html'>关于核准2件特殊标志登记的公告（第543号）</a>")
    [only] = announcements(page)
    assert (only["number"], only["date"], only["column"]) == ("637", "2025-07-21", "1400")
    # 有的公告把内网地址写进了链接，一律换成官网域名
    assert _attachment('<a href="http://10.0.0.1:8080/module/download/downfile.jsp?a=1&amp;filename=x.pdf">').startswith("https://www.cnipa.gov.cn/module/")


def test_two_registers_become_one():
    found = {"items": [{"name": "黄岩蜜桔", "province": "", "holder": "", "number": "663", "date": "", "url": "u"}]}
    rows = [{"name": "黄岩蜜橘", "province": "浙江省", "holder": "黄岩果树站", "number": "AGI02469", "date": "2018", "url": "a"},
            {"name": "临海蜜桔", "province": "浙江省", "holder": "临海特产站", "number": "AGI02861", "date": "2020", "url": "b"}]
    assert add_agri(found, rows) == 1
    by = {e["name"]: e for e in found["items"]}
    assert by["黄岩蜜桔"]["number"] == "663" and by["黄岩蜜桔"]["holder"] == "黄岩果树站"
    assert geo_ref(by["临海蜜桔"]) == "农业农村部登记 AGI02861" and "第 663 号" in geo_ref(by["黄岩蜜桔"])
    assert plain_name("狼牙山柿子（磨盘柿） ") == "狼牙山柿子"


def test_lookup():
    assert geo_search("连州菜心")[0]["name"] == "连州菜心"
    assert {"水城猕猴桃", "周至猕猴桃"} <= {e["name"] for e in geo_search("猕猴桃")}
    hits = panda_search("猕猴桃")
    assert hits[0]["stars"] == 3 and [e["stars"] for e in hits] == sorted((e["stars"] for e in hits), reverse=True)
    assert stars_text(3) == "三星" and "入围" in stars_text(0)


def test_panda_entry():
    e = _panda_entry({"productName": "秦星猕猴桃（翠香）", "pickingTime": "9月,10月,13月", "level": "三星，极佳(Outstanding)", "eategory": "猕猴桃",
                      "area": "陕西", "filePath": "/p/1.html"}, "周至县某合作社")
    assert (e["brand"], e["variety"], e["stars"], e["months"], e["category"]) == ("秦星猕猴桃", "翠香", 3, [9, 10], "水果")
