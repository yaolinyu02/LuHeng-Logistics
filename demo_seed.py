"""First-run demonstration dataset for the logistics dispatch system.

The seed uses the same service-layer commands as the real application.  A
temporary clock lets those commands write a believable, chronological history
(created → accepted/declined → loaded → in transit → completed/exception)
instead of several unrelated records stamped at the same second.  It is only
available on an empty installation and never touches a production database.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import traceback
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

# Running this file directly prepares an EMPTY installation with the demo
# dataset.  It is deliberately not reachable from the HTTP API: production
# data must never be overwritten by a demo request.
if __name__ == "__main__":
    _parser = argparse.ArgumentParser(
        description="为空的物流调度管理系统数据目录初始化演示数据（仅当尚无任何账号时允许）")
    _parser.add_argument(
        "--data-dir", default=os.environ.get("LOGISTICS_DATA_DIR"),
        help="数据目录，默认为 LOGISTICS_DATA_DIR；安装版请传 %%APPDATA%%\\物流调度管理系统")
    _args = _parser.parse_args()
    if not _args.data_dir:
        _parser.error("缺少 --data-dir（或环境变量 LOGISTICS_DATA_DIR）")
    os.environ["LOGISTICS_DATA_DIR"] = str(Path(_args.data_dir).expanduser().resolve())
    # The embedded Windows runtime ships a python314._pth file which does not
    # add the script folder to sys.path, so add our own server resources here.
    _here = str(Path(__file__).resolve().parent)
    if _here not in sys.path:
        sys.path.insert(0, _here)

import database as db
import services


class _Clock:
    def __init__(self, base: datetime):
        self.base = base
        self.now = base

    def set(self, hours: float = 0, minutes: float = 0) -> datetime:
        self.now = self.base + timedelta(hours=hours, minutes=minutes)
        return self.now

    def iso(self, hours: float = 0, minutes: float = 0) -> str:
        value = self.base + timedelta(hours=hours, minutes=minutes)
        return value.astimezone(db.APP_TZ).strftime("%Y-%m-%dT%H:%M:%S")


CLOCK: _Clock


def _fake_utcnow() -> str:
    return CLOCK.now.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _fake_local_now() -> datetime:
    return CLOCK.now.astimezone(db.APP_TZ)


def _go(hours: float = 0, minutes: float = 0) -> None:
    CLOCK.set(hours=hours, minutes=minutes)


def _actor(user_id: int) -> dict:
    with db.read_conn() as conn:
        row = conn.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
    if not row:
        raise RuntimeError(f"demo seed: user {user_id} missing")
    return services.actor_from_user(row, "127.0.0.1")


def _sid(result: dict, index: int = 0) -> int:
    return int(result["order"]["shipments"][index]["id"])


def _active_assignment_id(result: dict, index: int = 0) -> int:
    active = result["order"]["shipments"][index].get("active_assignment")
    if not active:
        raise RuntimeError("demo seed: expected an active assignment")
    return int(active["id"])


def _order_payload(factory_id: int, origin: str, destination: str, region_id: int,
                   pickup_start: str, pickup_end: str, deadline: str,
                   cargo: dict | None = None, legs: list[dict] | None = None,
                   notes: str = "", customer_freight: float = 0,
                   driver_freight: float = 0) -> dict:
    payload: dict[str, Any] = {
        "factory_id": factory_id,
        "origin": origin,
        "destination": destination,
        "destination_region_id": region_id,
        "pickup_start_at": pickup_start,
        "pickup_end_at": pickup_end,
        "delivery_deadline_at": deadline,
        "notes": notes,
        "customer_freight_yuan": customer_freight,
    }
    if legs is not None:
        payload["legs"] = legs
    else:
        payload.update(cargo or {})
        payload["driver_freight_yuan"] = driver_freight
    return payload


def _cargo(name: str, description: str, weight: float, volume: float, min_length: float,
           body: str | None, *, rain: bool = False, shock: bool = False,
           precision: bool = False, machinery: bool = False, notes: str = "",
           driver_freight: float = 0, customer_freight: float | None = None) -> dict:
    item = {
        "cargo_name": name,
        "cargo_description": description,
        "weight_kg": weight,
        "volume_m3": volume,
        "min_length_m": min_length,
        "required_body_type": body,
        "rain_sensitive": rain,
        "shock_sensitive": shock,
        "precision_sensitive": precision,
        "large_machinery": machinery,
        "notes": notes,
        "driver_freight_yuan": driver_freight,
    }
    if customer_freight is not None:
        item["customer_freight_yuan"] = customer_freight
    return item


def _track(actor: dict, shipment_id: int, at_hours: float, status: str, location: str,
           province: str, city: str, eta_hours: float | None, note: str) -> None:
    _go(hours=at_hours)
    payload: dict[str, Any] = {
        "status": status,
        "location_text": location,
        "location_province": province,
        "location_city": city,
        "note": note,
    }
    if eta_hours is not None:
        payload["eta_at"] = CLOCK.iso(hours=eta_hours)
    services.add_tracking(actor, shipment_id, payload)


def _seed(gm: dict, chenlin: dict, zhouyu: dict) -> dict[str, int]:
    """Create all master data and transaction examples.

    Caller has installed the fake clock and holds the write lock.  Master data
    is created at the current time; operational timestamps below are offsets in
    hours relative to that same real starting moment.
    """
    _go(hours=0)
    region_ids = {}
    for name in ("苏北", "苏南", "沪宁线", "浙北", "皖东", "京津冀"):
        region_ids[name] = services.create_region(gm, {"name": name})["region"]["id"]

    factories: dict[str, int] = {}
    factory_payloads = [
        {
            "code": "JX", "name": "南京精工机械制造有限公司", "contact_name": "王建国",
            "contact_phone": "025-5550-3101", "province": "江苏省", "city": "南京市",
            "address": "南京市江宁区智能制造产业园经一路 18 号",
            "usual_cargo": "大型工程机械主机及耐磨部件，常需 13 米以上平板车；偶尔发运怕雨淋的精密小器械，需 4.2 米厢式车并防震。",
            "notes": "长期客户。装货需提前预约叉车，出场前核对设备固定和防雨措施。",
        },
        {
            "code": "SZ", "name": "苏州华辰精密器械有限公司", "contact_name": "李婉清",
            "contact_phone": "0512-5550-3202", "province": "江苏省", "city": "苏州市",
            "address": "苏州市工业园区星湖街 88 号精密制造园 3 号楼",
            "usual_cargo": "精密小器械、伺服组件：单件轻、怕雨、怕震，常需 4.2 米厢式车。",
            "notes": "装卸轻拿轻放。司机到场后联系成品库李婉清。",
        },
        {
            "code": "WX", "name": "无锡远航重装科技有限公司", "contact_name": "赵海涛",
            "contact_phone": "0510-5550-3303", "province": "江苏省", "city": "无锡市",
            "address": "无锡市新吴区临港装备产业园兴港路 26 号",
            "usual_cargo": "大型重装设备与钢结构件，常需 13.5 米以上平板车。",
            "notes": "厂区有限高，进厂前联系门卫。大型机械装车由厂方负责吊装。",
        },
        {
            "code": "CZ", "name": "常州新程汽配有限公司", "contact_name": "孙敏",
            "contact_phone": "0519-5550-3404", "province": "江苏省", "city": "常州市",
            "address": "常州市武进区高新区龙飞路 12 号",
            "usual_cargo": "汽车配件批量件：多为 9.6 米或 6.8 米厢式车，防雨要求高。",
            "notes": "试运行阶段由陈琳跟进；因区域调度分工调整，现由周瑜统一负责。",
        },
        {
            "code": "YC", "name": "盐城海陆新能源装备有限公司", "contact_name": "吴志成",
            "contact_phone": "0515-5550-3505", "province": "江苏省", "city": "盐城市",
            "address": "盐城市亭湖区环保科技城海陆大道 9 号",
            "usual_cargo": "风电配套设备、新能源装备结构件，多为大型机械，需 13.5 米以上平板车。",
            "notes": "新签约工厂，尚待总经理分配主责调度员；可在演示中体验分配和留痕。",
        },
    ]
    for item in factory_payloads:
        created = services.create_factory(gm, item)["factory"]
        factories[item["code"]] = int(created["id"])

    # Assignments deliberately include one unchanged factory (YC) and a real
    # transfer of CZ from 陈琳 to 周瑜 so the audit/history screens are not empty.
    _go(hours=-30)
    services.assign_factory(gm, factories["CZ"], {
        "dispatcher_user_id": chenlin["id"],
        "reason": "试运行阶段暂由陈琳负责常州新程汽配的订单对接",
    })
    _go(hours=-20)
    services.assign_factory(gm, factories["CZ"], {
        "dispatcher_user_id": zhouyu["id"],
        "reason": "片区调度分工调整：陈琳继续负责南京、苏州工厂，常州新程汽配改由周瑜主责",
    })
    _go(hours=0)
    for code, owner, reason in (
        ("JX", chenlin, "开业筹备：总经理分配南京精工机械由陈琳主责"),
        ("SZ", chenlin, "开业筹备：总经理分配苏州华辰精密由陈琳主责"),
        ("WX", zhouyu, "开业筹备：总经理分配无锡远航重装由周瑜主责"),
    ):
        services.assign_factory(gm, factories[code], {
            "dispatcher_user_id": owner["id"], "reason": reason,
        })

    # Maintainable vehicle template dictionary.  Values are public reference
    # figures recorded with their source, not immutable truths or legal advice.
    template_specs = [
        {
            "name": "4.2 米厢式车（参考）", "body_type": "box", "length_m": 4.2,
            "inner_length_m": 4.14, "inner_width_m": 2.1, "inner_height_m": 2.1,
            "rated_load_kg": 1495, "volume_m3": 18.26,
            "rain_protected": True, "shock_protected": False, "precision_suitable": False,
            "machinery_suitable": False,
            "notes": "参考福田奥铃 TS 4.2 米厢式车公开参数：货厢约 4.14×2.1×2.1m，公告额定载质量 1495kg。实际以车辆登记证、出厂资料和实车为准；防震/精密运输能力需按实车配置单独维护。",
            "source_title": "卡车之家 · 福田奥铃 TS 4.2 米厢式参数参考",
            "source_url": "https://product.360che.com/m191/47818_param.html",
        },
        {
            "name": "6.8 米厢式车（参考）", "body_type": "box", "length_m": 6.8,
            "inner_length_m": 6.8, "inner_width_m": 2.3, "inner_height_m": 2.5,
            "rated_load_kg": 7200, "volume_m3": 39.1,
            "rain_protected": True, "shock_protected": False, "precision_suitable": False,
            "machinery_suitable": False,
            "notes": "参考江淮威铃 6.8 米厢式车公开配置：货厢约 6.8×2.3×2.5m，参考额定载质量约 7.2 吨。车厢尺寸与载重因公告、底盘和上装而异，仅作建账起点。",
            "source_title": "卡车之家 · 江淮威铃 6.8 米厢式车型参考",
            "source_url": "https://product.360che.com/price/c1_s64_b1146_s102_p56.8.html",
        },
        {
            "name": "9.6 米厢式车（参考）", "body_type": "box", "length_m": 9.6,
            "inner_length_m": 9.6, "inner_width_m": 2.45, "inner_height_m": 2.57,
            "rated_load_kg": 13870, "volume_m3": 60.45,
            "rain_protected": True, "shock_protected": False, "precision_suitable": False,
            "machinery_suitable": False,
            "notes": "参考东风天龙 9.6 米厢式车公开参数：货厢约 9.6×2.45×2.57m，公告额定载质量约 13.87 吨。实际以登记证和实车测量为准。",
            "source_title": "卡车之家 · 东风天龙 9.6 米厢式参数参考",
            "source_url": "https://product.360che.com/m187/46809_param.html",
        },
        {
            "name": "13.5 米平板车（参考）", "body_type": "flatbed", "length_m": 13.5,
            "rated_load_kg": 34000, "volume_m3": None,
            "rain_protected": False, "shock_protected": False, "precision_suitable": False,
            "machinery_suitable": True,
            "notes": "参考临通 LTL9400TDP 低平板运输车公告：车长约 13.5/13.75 米，额定载质量约 34 吨；开放式平板不按容积强校验。桥式/低平板结构与普通平板不同，实际参数与通行条件请按登记证、公告和当地规定核验后修改。",
            "source_title": "17vin · 临通 LTL9400TDP 低平板运输车公告参考",
            "source_url": "https://www.17vin.com/gonggao/235556/LTL9400TDP.html",
        },
        {
            "name": "17.5 米平板车（参考）", "body_type": "flatbed", "length_m": 17.5,
            "rated_load_kg": 30000, "volume_m3": None,
            "rain_protected": False, "shock_protected": False, "precision_suitable": False,
            "machinery_suitable": True,
            "notes": "公开物流行业资料参考：17.5 米低平板车常见参考载重约 30 吨；不同公告批次、年份、轴数及实际车况差异很大，部分资料来源给出其他数值。该类车辆属于专用运输车辆，通常仅适用于不可拆解大件，通行受车型政策、线路和时间限制；此处仅作演示建档起点，请核验当地规定、通行许可及实车登记证后修改。",
            "source_title": "土牛网 · 17.5 米低平板车公开资料参考",
            "source_url": "https://www.tn56.com/wuliuboke/4390.html",
        },
    ]
    templates: dict[str, int] = {}
    for spec in template_specs:
        templates[spec["length_m"]] = int(services.create_template(gm, spec)["id"])

    _go(hours=0)
    vehicles: dict[str, int] = {}
    vehicle_specs = [
        {"plate_no": "苏AD1351", "name": "解放 J6 · 13.5 米平板", "template_id": templates[13.5]},
        {"plate_no": "苏AD1752", "name": "重汽豪沃 · 17.5 米低平板", "template_id": templates[17.5]},
        {
            "plate_no": "苏E42003", "name": "4.2 米精密运输厢车 · 防震改装",
            "template_id": templates[4.2], "shock_protected": True, "precision_suitable": True,
            "notes": "演示车辆档案：在 4.2 米厢式车基础上配置防雨车厢、减震装置和精密货物紧固方案。具体载重、容积与能力标记以实车为准。",
        },
        {"plate_no": "苏D09604", "name": "东风天龙 · 9.6 米厢式", "template_id": templates[9.6]},
        {"plate_no": "苏J06805", "name": "江淮威铃 · 6.8 米厢式", "template_id": templates[6.8]},
        {"plate_no": "苏A13506", "name": "13.5 米平板 · 机动车辆", "template_id": templates[13.5]},
        {
            "plate_no": "苏E42007", "name": "4.2 米精密运输厢车 · 合作车队",
            "template_id": templates[4.2], "shock_protected": True, "precision_suitable": True,
            "notes": "演示车辆档案：合作车队精密运输车，具备防雨、减震/防震配置及精密货物运输条件；以实车核验为准。",
        },
    ]
    for spec in vehicle_specs:
        vehicles[spec["plate_no"]] = int(services.create_vehicle(gm, spec)["id"])

    drivers: dict[str, int] = {}
    driver_specs = [
        {
            "employee_no": "SJ001", "name": "顾海峰", "phone": "138-0000-1001",
            "category": "internal", "region_ids": [region_ids["苏北"], region_ids["沪宁线"], region_ids["京津冀"]],
            "vehicle_id": vehicles["苏AD1351"], "binding_reason": "长期固定驾驶苏AD1351，主跑苏北与京津冀线路",
            "notes": "内部专职司机，大型机械运输经验丰富，熟悉进京线路。",
        },
        {
            "employee_no": "SJ002", "name": "林晓东", "phone": "138-0000-1002",
            "category": "internal", "region_ids": [region_ids["苏南"], region_ids["浙北"], region_ids["沪宁线"]],
            "vehicle_id": vehicles["苏AD1752"], "binding_reason": "长期固定驾驶苏AD1752低平板，负责大件及超长货物运输",
            "notes": "内部专职司机，17.5 米低平板经验丰富；出车前须核对大件运输许可和线路通行条件。",
        },
        {
            "employee_no": "HZ001", "name": "沈佳成", "phone": "138-0000-2003",
            "category": "partner", "region_ids": [region_ids["苏南"], region_ids["沪宁线"], region_ids["浙北"]],
            "vehicle_id": vehicles["苏E42003"], "binding_reason": "长期合作精密运输业务，固定使用苏E42003防震厢车",
            "notes": "合作司机，专注精密器械防震运输，主要服务苏州、南京、杭州方向。",
        },
        {
            "employee_no": "HZ002", "name": "韩志远", "phone": "138-0000-2004",
            "category": "partner", "region_ids": [region_ids["苏北"], region_ids["皖东"], region_ids["沪宁线"]],
            "vehicle_id": vehicles["苏D09604"], "binding_reason": "合作承运汽配厢式专线，固定使用苏D09604",
            "notes": "合作司机，熟悉常州、合肥及盐城方向汽配运输。",
        },
        {
            "employee_no": "SJ003", "name": "周凯", "phone": "138-0000-1005",
            "category": "internal", "region_ids": [region_ids["苏北"], region_ids["皖东"]],
            "vehicle_id": vehicles["苏J06805"], "binding_reason": "长期固定驾驶苏J06805，主跑盐城、徐州、合肥线路",
            "notes": "内部专职司机，主要承运中小型设备及汽配批量件。",
        },
        {
            "employee_no": "HZ003", "name": "徐宁", "phone": "138-0000-2006",
            "category": "partner", "region_ids": [region_ids["苏南"], region_ids["浙北"], region_ids["沪宁线"]],
            "vehicle_id": vehicles["苏E42007"], "binding_reason": "合作精密运输车组，固定使用苏E42007防震厢车",
            "notes": "合作司机，主要服务苏南、浙北精密货物；有自主接单权，可因车辆档期拒绝任务。",
        },
    ]
    for spec in driver_specs:
        drivers[spec["name"]] = int(services.create_driver(gm, spec)["driver"]["id"])

    # Helpful aliases for readable flows below.
    D1, D2, D3 = drivers["顾海峰"], drivers["林晓东"], drivers["沈佳成"]
    D4, D5, D6 = drivers["韩志远"], drivers["周凯"], drivers["徐宁"]
    V1, V2, V3 = vehicles["苏AD1351"], vehicles["苏AD1752"], vehicles["苏E42003"]
    V4, V5, V6 = vehicles["苏D09604"], vehicles["苏J06805"], vehicles["苏A13506"]
    V7 = vehicles["苏E42007"]

    services.update_settings(gm, {
        "stale_hours": 4, "pending_hours": 4, "confirm_hours": 2,
        "backup_interval_hours": 6, "backup_retention": 40,
    })

    order_count = 0

    # ------------------------------------------------------------------
    # A · 已完成：南京 → 北京，大型机械。曾从林晓东改派给顾海峰。
    # ------------------------------------------------------------------
    _go(hours=-72)
    result = services.create_order(chenlin, _order_payload(
        factories["JX"], "南京", "北京", region_ids["京津冀"],
        CLOCK.iso(hours=-69), CLOCK.iso(hours=-67), CLOCK.iso(hours=-36),
        _cargo("大型工程机械主机", "履带式工程机械主机，需平板车整体运输并可靠固定。",
               28500, 32, 13.5, "flatbed", machinery=True,
               notes="重心偏低，装车时使用防滑垫和紧固带，运输途中避免急刹。"),
        notes="大件主机一车直达北京大兴客户项目现场，到达前联系收货负责人。",
        customer_freight=18500, driver_freight=13800,
    ))
    order_count += 1
    a_id, a_ship = int(result["order"]["id"]), _sid(result)
    _go(hours=-71.75)
    result = services.assign_shipment(chenlin, a_ship, {"driver_id": D2, "vehicle_id": V2, "driver_freight_yuan": 13200})
    services.respond_assignment(chenlin, _active_assignment_id(result), {"response": "accepted", "reason": "已确认装车时间，按时到场。"})
    _go(hours=-71.25)
    result = services.reassign_shipment(chenlin, a_ship, {
        "driver_id": D1, "vehicle_id": V1, "reason": "客户复核设备外形后建议采用 13.5 米平板装运，为沿用长期承运车组并统一加固方案，改派顾海峰执行。",
        "driver_freight_yuan": 13800,
    })
    services.respond_assignment(chenlin, _active_assignment_id(result), {"response": "accepted", "reason": "已确认，提前到场检查车辆和加固材料。"})
    _track(chenlin, a_ship, -67, "loaded", "南京精工机械装车区", "江苏", "南京", -43,
           "大型机械主机已装车并完成加固，防滑垫、紧固带检查正常。")
    _track(chenlin, a_ship, -64, "in_transit", "京沪高速淮安段", "江苏", "淮安", -43,
           "电话回访：车辆运行正常，沿京沪高速北行，路况畅通。")
    _track(chenlin, a_ship, -51, "in_transit", "山东境内德州服务区", "山东", "德州", -43,
           "司机反馈已进入山东境内，在服务区休整后继续北上，货物固定无松动。")
    _track(chenlin, a_ship, -43.5, "arrived", "北京大兴物流园卸货区", "北京", "北京", -43.5,
           "已到达卸货地，车辆停靠指定卸货区，等待客户安排卸载。")
    _track(chenlin, a_ship, -41, "completed", "北京大兴物流园卸货区", "北京", "北京", None,
           "客户已签收，设备外观完好，任务完成并释放司机和车辆。")

    # ------------------------------------------------------------------
    # E · 常州 → 合肥，9.6 米厢式；在途异常，最近 8 小时未更新且 ETA 已过。
    # ------------------------------------------------------------------
    _go(hours=-13)
    result = services.create_order(zhouyu, _order_payload(
        factories["CZ"], "常州", "合肥", region_ids["皖东"],
        CLOCK.iso(hours=-12), CLOCK.iso(hours=-10), CLOCK.iso(hours=5),
        _cargo("汽车制动系统配件", "批量汽配，纸箱托盘包装，整车怕雨淋。",
               7600, 32, 9.6, "box", rain=True,
               notes="车厢门封闭、防雨布齐全；到厂区后按卸货口指引停靠。"),
        notes="客户产线急需，务必按预计时间到货；途中异常时第一时间联系调度。",
        customer_freight=5200, driver_freight=3900,
    ))
    order_count += 1
    e_id, e_ship = int(result["order"]["id"]), _sid(result)
    _go(hours=-12.5)
    result = services.assign_shipment(zhouyu, e_ship, {"driver_id": D4, "vehicle_id": V4, "driver_freight_yuan": 3900})
    services.respond_assignment(zhouyu, _active_assignment_id(result), {"response": "accepted", "reason": "已确认车况正常，按约定时间到场装货。"})
    _track(zhouyu, e_ship, -11.5, "loaded", "常州新程汽配成品仓", "江苏", "常州", 1,
           "配件已装车并核对件数，纸箱外观干燥完好，车厢防雨检查通过。")
    _track(zhouyu, e_ship, -10, "in_transit", "沪蓉高速南京段", "江苏", "南京", 1,
           "司机反馈已上高速，路况正常，预计中午前后到达合肥。")
    _track(zhouyu, e_ship, -8, "exception", "沪蓉高速南京江宁段应急停靠带", "江苏", "南京", -2,
           "车辆水温偏高，司机已停靠应急车道检查并联系维修救援；货物固定完好、无破损。正在协调备用方案，请总经理关注。")

    # ------------------------------------------------------------------
    # B · 南京 → 北京，大型机械。内部司机先无法接单，重派顾海峰；在途 6 小时未更新且 ETA 已过 1 小时。
    # ------------------------------------------------------------------
    _go(hours=-12)
    result = services.create_order(chenlin, _order_payload(
        factories["JX"], "南京", "北京", region_ids["京津冀"],
        CLOCK.iso(hours=-10.5), CLOCK.iso(hours=-10), CLOCK.iso(hours=8),
        _cargo("数控龙门铣床工作台", "大型机械部件，13.5 米平板车运输；随车配备防雨篷布，装车后覆盖加固。",
               24800, 28, 13.5, "flatbed", machinery=True,
               notes="工作台面已涂防锈油并加盖雨布，吊装点已作明显标识。"),
        notes="客户要求上午送达，优先选择熟悉进京线路的司机。",
        customer_freight=19500, driver_freight=15100,
    ))
    order_count += 1
    b_id, b_ship = int(result["order"]["id"]), _sid(result)
    _go(hours=-11.5)
    result = services.assign_shipment(chenlin, b_ship, {"driver_id": D2, "vehicle_id": V2, "driver_freight_yuan": 14500})
    _go(hours=-11.25)
    services.respond_assignment(chenlin, _active_assignment_id(result), {
        "response": "unable", "reason": "突发急性肠胃炎，已向车队报备并就医，本趟长途任务确实无法执行。",
    })
    _go(hours=-11)
    result = services.assign_shipment(chenlin, b_ship, {"driver_id": D1, "vehicle_id": V1, "driver_freight_yuan": 15100})
    _go(hours=-10.75)
    services.respond_assignment(chenlin, _active_assignment_id(result), {"response": "accepted", "reason": "已确认，车辆和防雨物资齐备，准时到场。"})
    _track(chenlin, b_ship, -10, "loaded", "南京精工机械装车区", "江苏", "南京", -1,
           "工作台已装车，底部防滑垫及紧固带固定到位，加盖双层防雨布。")
    _track(chenlin, b_ship, -6, "in_transit", "河北境内沧州段", "河北", "沧州", -1,
           "电话回访：司机反馈已进入河北境内，路况正常，预计一小时内到达北京。已提醒进城后及时回报位置。")

    # ------------------------------------------------------------------
    # D · 苏州 → 杭州，精密小器械，4.2 米防震厢车。合作司机徐宁拒绝，沈佳成接单后在途正常。
    # ------------------------------------------------------------------
    _go(hours=-6)
    result = services.create_order(chenlin, _order_payload(
        factories["SZ"], "苏州", "杭州", region_ids["浙北"],
        CLOCK.iso(hours=-4.5), CLOCK.iso(hours=-3.5), CLOCK.iso(hours=4),
        _cargo("工业伺服驱动器精密组件", "木箱防震包装，怕雨、怕震，属精密器械，禁止倒置和剧烈颠簸。",
               680, 6.5, 4.2, "box", rain=True, shock=True, precision=True,
               notes="木箱外贴防潮、防震和向上标签；每箱毛重不超过 120kg，轻装轻卸。"),
        notes="客户研发线试用件，时效要求高，送达前提前 30 分钟联系收货人。",
        customer_freight=3600, driver_freight=2550,
    ))
    order_count += 1
    d_id, d_ship = int(result["order"]["id"]), _sid(result)
    _go(hours=-5.75)
    result = services.assign_shipment(chenlin, d_ship, {"driver_id": D6, "vehicle_id": V7, "driver_freight_yuan": 2400})
    _go(hours=-5.5)
    services.respond_assignment(chenlin, _active_assignment_id(result), {
        "response": "refused", "reason": "车辆已被长期客户临时预约，本时段无法安排，抱歉无法接单。",
    })
    _go(hours=-5.25)
    result = services.assign_shipment(chenlin, d_ship, {"driver_id": D3, "vehicle_id": V3, "driver_freight_yuan": 2550})
    _go(hours=-5)
    services.respond_assignment(chenlin, _active_assignment_id(result), {"response": "accepted", "reason": "已确认，防震厢车已检查，准时到场装货。"})
    _track(chenlin, d_ship, -3.5, "loaded", "苏州华辰精密器械成品库", "江苏", "苏州", 2.5,
           "防震包装复核完成，已装车并可靠固定；车厢防雨密封和减震装置检查正常。")
    _track(chenlin, d_ship, -1.5, "in_transit", "浙江境内嘉兴段", "浙江", "嘉兴", 2.5,
           "电话回访：司机反馈路况平稳，防雨防震措施正常，预计傍晚到达杭州。")

    # ------------------------------------------------------------------
    # F · 无锡 → 连云港，大型机械，待调度已超过 4 小时（未处理提醒）。
    # ------------------------------------------------------------------
    _go(hours=-5)
    result = services.create_order(zhouyu, _order_payload(
        factories["WX"], "无锡", "连云港", region_ids["苏北"],
        CLOCK.iso(hours=5), CLOCK.iso(hours=7), CLOCK.iso(hours=30),
        _cargo("矿用刮板输送机主机", "大型重装设备模块，超大件，需 13.5 米以上平板车。",
               30500, 22, 13.5, "flatbed", machinery=True,
               notes="已拆分为可运输模块，单件最重不超过 30.5 吨；装车由厂方行车吊装，随车提供吊点图。"),
        notes="客户现场施工窗口为明日，须安排合适平板车并确认司机可接单。",
        customer_freight=16800, driver_freight=12500,
    ))
    order_count += 1
    f_id, f_ship = int(result["order"]["id"]), _sid(result)

    # ------------------------------------------------------------------
    # J · 苏州 → 杭州，客户取消。保留订单、取消原因、操作日志与时间线。
    # ------------------------------------------------------------------
    _go(hours=-4)
    result = services.create_order(chenlin, _order_payload(
        factories["SZ"], "苏州", "杭州", region_ids["浙北"],
        CLOCK.iso(hours=8), CLOCK.iso(hours=10), CLOCK.iso(hours=24),
        _cargo("精密编码器组件", "木箱包装，怕雨、怕震、属精密件。",
               560, 4.2, 4.2, "box", rain=True, shock=True, precision=True,
               notes="新品试产发运计划；取消前尚未派车。"),
        notes="客户新品试产发运计划，等待客户最终确认后派车。",
        customer_freight=2800, driver_freight=1900,
    ))
    order_count += 1
    j_id = int(result["order"]["id"])
    _go(hours=-3.5)
    services.cancel_order(chenlin, j_id, {"reason": "客户项目排期调整，暂时取消本次运输；客户表示确认新排期后再重新登记。"})

    # ------------------------------------------------------------------
    # C · 无锡 → 上海临港，大件 17.5 米平板；已提交给林晓东，超过 2 小时待确认。
    # ------------------------------------------------------------------
    _go(hours=-3.5)
    result = services.create_order(zhouyu, _order_payload(
        factories["WX"], "无锡", "上海临港", region_ids["沪宁线"],
        CLOCK.iso(hours=3), CLOCK.iso(hours=5), CLOCK.iso(hours=18),
        _cargo("大型压力容器筒体", "不可拆解大件筒体，需 17.5 米低平板并办理超限运输通行手续。",
               28500, 25, 17.0, "flatbed", machinery=True,
               notes="筒体直径较大，装车后需检查绑扎和警示标志；通行路线须避开限高、限宽路段。"),
        notes="已与客户确认装车窗口，需尽快确认司机；请一并核实超限运输线路与许可。",
        customer_freight=15800, driver_freight=11400,
    ))
    order_count += 1
    c_id, c_ship = int(result["order"]["id"]), _sid(result)
    _go(hours=-3)
    services.assign_shipment(zhouyu, c_ship, {"driver_id": D2, "vehicle_id": V2, "driver_freight_yuan": 11400})
    # Left in pending_confirmation on purpose.  Compute alerts with the real clock.

    # ------------------------------------------------------------------
    # G · 苏州 → 南京，精密件，待调度；候选可推荐沈佳成或徐宁。
    # ------------------------------------------------------------------
    _go(hours=-1)
    result = services.create_order(chenlin, _order_payload(
        factories["SZ"], "苏州", "南京", region_ids["沪宁线"],
        CLOCK.iso(hours=6), CLOCK.iso(hours=8), CLOCK.iso(hours=20),
        _cargo("伺服电机精密组件", "已做木箱防震包装，怕雨、怕震、属精密件。",
               820, 5.8, 4.2, "box", rain=True, shock=True, precision=True,
               notes="须使用防震厢式车，避免急刹和颠簸，装卸时轻拿轻放。"),
        notes="苏州华辰新增小批量订单，由主责调度员陈琳录入并跟进。",
        customer_freight=3100, driver_freight=2200,
    ))
    order_count += 1
    g_id, g_ship = int(result["order"]["id"]), _sid(result)

    # ------------------------------------------------------------------
    # H · 常州 → 合肥，汽配，6.8 米厢式，待调度。
    # ------------------------------------------------------------------
    _go(hours=-0.5)
    result = services.create_order(zhouyu, _order_payload(
        factories["CZ"], "常州", "合肥", region_ids["皖东"],
        CLOCK.iso(hours=4), CLOCK.iso(hours=6), CLOCK.iso(hours=16),
        _cargo("汽车传感器及线束总成", "纸箱托盘包装，防雨要求高。",
               5200, 28, 6.8, "box", rain=True,
               notes="纸箱托盘包装，运输途中保持车门封闭，防止雨淋受潮。"),
        notes="客户临时补货订单，优先匹配周瑜名下熟悉皖东线路的车组。",
        customer_freight=4200, driver_freight=3050,
    ))
    order_count += 1
    h_id, h_ship = int(result["order"]["id"]), _sid(result)

    # ------------------------------------------------------------------
    # I · 南京 → 徐州，一票两车：一张客户订单拆成大型机械和精密件两个运输任务。
    # ------------------------------------------------------------------
    _go(minutes=-20)
    result = services.create_order(chenlin, _order_payload(
        factories["JX"], "南京", "徐州", region_ids["苏北"],
        CLOCK.iso(hours=7), CLOCK.iso(hours=9), CLOCK.iso(hours=32),
        legs=[
            _cargo("矿用减速机大型壳体", "大型铸造壳体，重心偏低，需平板车可靠固定。",
                   26500, 16, 13.0, "flatbed", machinery=True, driver_freight=16800, customer_freight=21800,
                   notes="厂内叉车装车，客户自备吊具卸货。"),
            _cargo("配套精密轴承组件", "已木箱包装，怕雨、怕震、属精密件。",
                   860, 4.8, 4.2, "box", rain=True, shock=True, precision=True, driver_freight=2800, customer_freight=3000,
                   notes="与主机同批发运，可分批到达；卸货时轻拿轻放。"),
        ],
        notes="客户一票两车：大型壳体与精密轴承组件必须同批发运，请分别安排合适车辆并保持跟踪。",
        customer_freight=24800,
    ))
    order_count += 1
    i_id = int(result["order"]["id"])
    i_ships = [int(s["id"]) for s in result["order"]["shipments"]]
    assert len(i_ships) == 2

    # Persist demo marker only after every step succeeded.
    _go(hours=0)
    with db.write_tx() as conn:
        conn.execute(
            "INSERT INTO settings(key,value,updated_by,updated_at) VALUES ('is_demo','1',?,?) "
            "ON CONFLICT(key) DO UPDATE SET value='1',updated_by=excluded.updated_by,updated_at=excluded.updated_at",
            (gm["id"], db.utcnow()),
        )
        services._audit(conn, gm, "system.demo_seed", "settings", "demo", "演示数据集",
                        {"note": "首次启动加载演示数据；所有演示密码仅用于演示环境，请在实际使用前修改。",
                         "orders": order_count, "source": "内嵌公开车型参数参考，车辆可按实车维护"})
    with db.read_conn() as conn:
        counts = {
            "users": conn.execute("SELECT COUNT(*) FROM users").fetchone()[0],
            "factories": conn.execute("SELECT COUNT(*) FROM factories").fetchone()[0],
            "drivers": conn.execute("SELECT COUNT(*) FROM drivers").fetchone()[0],
            "vehicles": conn.execute("SELECT COUNT(*) FROM vehicles").fetchone()[0],
            "orders": conn.execute("SELECT COUNT(*) FROM customer_orders").fetchone()[0],
            "shipments": conn.execute("SELECT COUNT(*) FROM shipments").fetchone()[0],
            "tracking_updates": conn.execute("SELECT COUNT(*) FROM tracking_updates").fetchone()[0],
            "audit_logs": conn.execute("SELECT COUNT(*) FROM audit_logs").fetchone()[0],
        }
    return counts


def _remove_failed_seed() -> None:
    """Return an empty installation to the initial setup state after a failure."""
    for suffix in ("", "-wal", "-shm"):
        path = Path(str(db.DB_PATH) + suffix)
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass
    try:
        db.init_schema()
    except Exception:
        traceback.print_exc()


def seed_demo(ip: str = "") -> dict:
    """Populate a new installation with the complete demonstration dataset.

    Raises an ApiError when the database already has users. On an unexpected
    seeding failure the half-written demo database is removed, so the user can
    safely choose either "load demo" again or manual initialisation.
    """
    global CLOCK
    with db.WRITE_LOCK:
        db.init_schema()
        with db.read_conn() as conn:
            if conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] != 0:
                raise services.ApiError(409, "ALREADY_INITIALIZED",
                                        "系统已经完成初始化，不能再次加载演示数据，以免覆盖真实业务数据。")
        original_utcnow, original_local_now = db.utcnow, db.local_now
        CLOCK = _Clock(db.local_now().astimezone(db.APP_TZ).replace(microsecond=0))
        try:
            db.utcnow, db.local_now = _fake_utcnow, _fake_local_now
            services.bootstrap_gm({"display_name": "周明远", "username": "admin",
                                   "password": "Admin@123456"}, ip)
            with db.read_conn() as conn:
                gm_row = conn.execute("SELECT * FROM users WHERE username='admin'").fetchone()
            gm = services.actor_from_user(gm_row, ip)
            _go(hours=0)
            chenlin = services.create_user(gm, {"display_name": "陈琳", "username": "chenlin",
                                                "password": "Dispatch@123", "role": "dispatcher"})["user"]
            zhouyu = services.create_user(gm, {"display_name": "周瑜", "username": "zhouyu",
                                               "password": "Dispatch@123", "role": "dispatcher"})["user"]
            chenlin, zhouyu = _actor(chenlin["id"]), _actor(zhouyu["id"])
            counts = _seed(gm, chenlin, zhouyu)
            return {"ok": True, "demo": True, "counts": counts,
                    "accounts": [
                        {"username": "admin", "password": "Admin@123456", "role": "调度总经理"},
                        {"username": "chenlin", "password": "Dispatch@123", "role": "调度业务员"},
                        {"username": "zhouyu", "password": "Dispatch@123", "role": "调度业务员"},
                    ]}
        except Exception as exc:
            db.utcnow, db.local_now = original_utcnow, original_local_now
            _remove_failed_seed()
            if isinstance(exc, services.ApiError):
                raise
            traceback.print_exc()
            raise services.ApiError(500, "DEMO_SEED_FAILED",
                                    "加载演示数据失败，数据库已恢复为首次使用状态，请重试或改为手工创建管理员。") from exc
        finally:
            db.utcnow, db.local_now = original_utcnow, original_local_now


def _main() -> None:
    """Initialize a brand-new data directory from the packaged runtime."""
    try:
        db.init_schema()
        result = seed_demo()
    except services.ApiError as exc:
        print(f"无法初始化演示数据：{exc.message}（{exc.code}）", file=sys.stderr)
        raise SystemExit(2) from exc
    print("演示数据初始化成功。")
    print(f"数据文件：{db.DB_PATH}")
    for account in result.get("accounts", []):
        print(f"  {account['role']}：{account['username']} / {account['password']}")
    print("下一步：重新启动物流调度管理系统，并用以上账号登录。")
    print(json.dumps({"ok": True, "counts": result.get("counts", {})}, ensure_ascii=False))


if __name__ == "__main__":
    _main()
