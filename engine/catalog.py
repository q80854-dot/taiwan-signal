"""資料集目錄。新增來源：在 DATASETS 加一筆；鍵名、主機要在 crawler.registry 已登記的使用範圍內。

rule（完整性規則，見 expect.py）：
  universe  全市場清單型：應有清單＝已上市（櫃）公司 − 官方公告停止交易；另比對前一次有、這次消失的代號
  subset    只列「有交易」的清單型（三大法人）：缺某檔不代表漏抓，只能用官方宣告筆數、代號合理性與「隔天複查是否還在變」判定
  filing    申報型（月營收）：到期前只算收件中，到期後才列缺漏
  roster    有清單但沒有完全對得上的官方名冊（融資融券、估值、上櫃外資持股）：和前 5 個資料日的代號比，抓突然消失的；第一次保存沒得比，標「未判定」
  grid      固定組合型（期貨、選擇權三大法人、大額交易人）：每個商品（月份）底下的 members 都要在；另比對突然消失的商品
  sum       固定列加合計（三大法人買賣金額）：members 都要在，而且各項相加等於合計
  present   只保存原始檔，不判定齊不齊（照實標「未判定」）
slots：在哪幾個時段抓。早上那次是隔天定案複查，資料日是前一個交易日。
"""
from dataclasses import dataclass, field
from typing import Dict, Optional, Tuple

_TWO = "https://openapi.twse.com.tw/v1/"
_TWW = "https://www.twse.com.tw/rwd/zh/"
_TPX = "https://www.tpex.org.tw/openapi/v1/"
_FUT = "https://openapi.taifex.com.tw/v1/"

SLOT_EVENING, SLOT_NIGHT, SLOT_SETTLE = "1750", "2250", "0720"
SLOTS = (SLOT_EVENING, SLOT_NIGHT, SLOT_SETTLE)


@dataclass(frozen=True)
class Dataset:
    key: str
    name: str
    item: str                         # crawler.registry 的資料項目鍵（來源使用範圍、公布時間沿用那邊）
    market: str                       # TSE／OTC／TAIFEX／ALL
    url: str                          # 可含 {ymd}；沒有 {ymd} 的端點只給最新一份，資料日一律讀內容
    code_field: str = ""              # 逐列的鍵；多欄以 + 相接。陣列列用欄位序號
    date_field: str = ""              # 內容裡的資料日欄位
    period: str = "day"               # day／month
    rule: str = "present"
    slots: Tuple[str, ...] = (SLOT_NIGHT, SLOT_SETTLE)
    transport: str = "http"
    parser_ver: str = "1"
    noise: Tuple[str, ...] = field(default=())   # 不算內容變動的欄位（例如出表日期）
    members: Tuple[str, ...] = field(default=())   # grid／sum：每組必有的項目

    @property
    def dated(self) -> bool:
        return "{ymd}" in self.url


SAME_DATA = {"tse_quote_web": "tse_quote"}            # 同一份官方資料的另一個出口：任一個先拿到就算拿到
_ALL3 = (SLOT_EVENING, SLOT_NIGHT, SLOT_SETTLE)
_D = Dataset
_INV = ("自營商", "投信", "外資及陸資")
_LIST = [
    _D("tse_quote", "上市日行情", "tse_quote", "TSE", _TWO + "exchangeReport/STOCK_DAY_ALL", "Code", "Date", rule="universe"),
    # 1/1：上面那份開放資料隔天清晨才換檔，當天晚上一定還是前一天的。同一份行情，網站的每日收盤行情報表當天傍晚就有，
    # 所以晚上改向它要；只記有沒有準時與內容，不重複算進到齊率（rule=present）
    _D("tse_quote_web", "上市日行情（每日收盤行情報表）", "tse_quote", "TSE", _TWW + "afterTrading/MI_INDEX?date={ymd}&type=ALLBUT0999&response=json",
       "0", slots=(SLOT_EVENING, SLOT_NIGHT)),
    _D("otc_quote", "上櫃日行情", "otc_quote", "OTC", _TPX + "tpex_mainboard_quotes", "SecuritiesCompanyCode", "Date",
       rule="universe", slots=_ALL3),
    _D("inst_tse", "三大法人買賣超（上市）", "inst", "TSE", _TWW + "fund/T86?date={ymd}&selectType=ALLBUT0999&response=json",
       "0", rule="subset", slots=_ALL3),
    _D("inst_otc", "三大法人買賣超（上櫃）", "inst", "OTC", _TPX + "tpex_3insti_daily_trading", "SecuritiesCompanyCode", "Date",
       rule="subset", slots=_ALL3),
    _D("revenue_tse", "月營收（上市）", "monthly_revenue", "TSE", _TWO + "opendata/t187ap05_L", "公司代號", "資料年月",
       period="month", rule="filing", noise=("出表日期",)),
    _D("revenue_otc", "月營收（上櫃）", "monthly_revenue", "OTC", _TPX + "mopsfin_t187ap05_O", "公司代號", "資料年月",
       period="month", rule="filing", noise=("出表日期",)),
    _D("inst_amount", "三大法人買賣金額", "foreign", "TSE", _TWW + "fund/BFI82U?dayDate={ymd}&type=day&response=json", "0",
       rule="sum", members=("自營商(自行買賣)", "自營商(避險)", "投信", "外資及陸資(不含外資自營商)", "合計")),
    _D("margin_tse", "融資融券（上市）", "margin", "TSE", _TWW + "marginTrading/MI_MARGN?date={ymd}&selectType=ALL&response=json", "0",
       rule="roster"),
    _D("margin_otc", "融資融券（上櫃）", "margin", "OTC", _TPX + "tpex_mainboard_margin_balance", "SecuritiesCompanyCode", "Date",
       rule="roster"),
    _D("foreign_holding", "外資持股（上市）", "foreign_holding", "TSE",
       _TWW + "fund/MI_QFIIS?date={ymd}&selectType=ALLBUT0999&response=json", "0", rule="universe"),
    # 12/29 補登（站主 12/28 核准，只記錄）：上市用正式流程實際在用的當日報表，不是備援的 OpenAPI。
    # 存託憑證、剛上櫃的公司本來就不在估值表裡，用公司名冊比會天天誤報，所以和前幾天的代號比（roster）
    _D("valuation_tse", "本益比、殖利率、淨值比（上市）", "valuation", "TSE",
       _TWW + "afterTrading/BWIBBU_d?date={ymd}&selectType=ALL&response=json", "0", rule="roster"),
    _D("valuation_otc", "本益比、殖利率、淨值比（上櫃）", "valuation_otc", "OTC", _TPX + "tpex_mainboard_peratio_analysis",
       "SecuritiesCompanyCode", "Date", rule="roster"),
    _D("foreign_holding_otc", "外資持股（上櫃）", "foreign_holding_otc", "OTC", _TPX + "tpex_3insti_qfii",
       "SecuritiesCompanyCode", "Date", rule="roster", noise=("Rank",)),
    _D("taifex_futures", "期貨三大法人", "taifex_futures", "TAIFEX",
       _FUT + "MarketDataOfMajorInstitutionalTradersDetailsOfFuturesContractsBytheDate", "ContractCode+Item", "Date",
       rule="grid", members=_INV),
    _D("taifex_options", "選擇權三大法人", "taifex_options", "TAIFEX",
       _FUT + "MarketDataOfMajorInstitutionalTradersDetailsOfOptionsContractsBytheDate", "ContractCode+Item", "Date",
       rule="grid", members=_INV),
    _D("taifex_large", "大額交易人未沖銷", "taifex_large", "TAIFEX", _FUT + "OpenInterestOfLargeTradersFutures",
       "Contract+SettlementMonth+TypeOfTraders", "Date", rule="grid", members=("0", "1")),
]
DATASETS: Dict[str, Dataset] = {d.key: d for d in _LIST}


def get(key: str) -> Optional[Dataset]:
    return DATASETS.get(key)
