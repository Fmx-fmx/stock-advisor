"""A股 AI 量化模拟交易系统。

模块：
    utils      通用工具（日志、配置、重试、代码规则）
    datafeed   AkShare 数据获取与本地缓存
    features   因子工程（价量因子 + 横截面排名）
    model      滚动训练 LightGBM 打分模型
    strategy   选股与组合构建
    broker     A股规则模拟撮合（T+1、涨跌停、整手、费用）
    backtest   回测引擎
    report     自包含 HTML 报告
    paper      模拟盘账户与每日调仓
"""

__version__ = "1.0.0"
