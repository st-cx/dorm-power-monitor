"""电费预测模块 — ARIMA > 线性回归 > 简单平均"""

import datetime
import hashlib
import json
import logging
from typing import Dict, List, Optional

import numpy as np

from .constants import (MIN_DATA_POINTS_FOR_PREDICTION, PREDICTION_HISTORY_LIMIT,
                        PREDICTION_DAYS_AHEAD, DEFAULT_PRICE_PER_KWH)
from .analysis import rate_estimate
from .timeutils import time_utils

logger = logging.getLogger(__name__)

# 拟合斜率小于该值（度/天）视为"没有可用下降趋势"：
# 此时 balance/斜率 会爆炸成一个巨大的天数（被截断成 999），必须让后续引擎接手
MIN_TREND_SLOPE = 0.05

try:
    from statsmodels.tsa.arima.model import ARIMA
    HAS_STATSMODELS = True
except ImportError:
    ARIMA = None
    HAS_STATSMODELS = False

try:
    from sklearn.linear_model import LinearRegression
    HAS_SKLEARN = True
except ImportError:
    LinearRegression = None
    HAS_SKLEARN = False

try:
    import pandas as pd
    HAS_PANDAS = True
except ImportError:
    pd = None
    HAS_PANDAS = False


class PowerPredictor:
    """多引擎电费预测器"""

    CACHE_MAX_ENTRIES = 128          # 每次数据变化都会产生新 key，防无限增长

    def __init__(self):
        self._cache: Dict[str, Dict] = {}
        engines = []
        if HAS_STATSMODELS and HAS_PANDAS:
            engines.append("ARIMA")
        if HAS_SKLEARN:
            engines.append("LinearRegression")
        engines.append("SimpleAverage")
        logger.info("预测器初始化: %s", ", ".join(engines))

    def predict_days_left(self, history_data: List[Dict], current_balance: float,
                          price_per_kwh: float = DEFAULT_PRICE_PER_KWH) -> Dict:
        if len(history_data) < MIN_DATA_POINTS_FOR_PREDICTION:
            return self._fallback(history_data, current_balance,
                                  f"数据不足({len(history_data)}<{MIN_DATA_POINTS_FOR_PREDICTION})",
                                  price_per_kwh)

        cache_key = self._cache_key(history_data, current_balance, price_per_kwh)
        if cache_key in self._cache:
            return self._cache[cache_key]

        recent = history_data[-PREDICTION_HISTORY_LIMIT:]
        result = None

        try:
            if HAS_STATSMODELS and HAS_PANDAS and len(recent) >= 20:
                result = self._arima(recent, current_balance, price_per_kwh)
                if result and result.get("confidence", 0) > 0.5:
                    self._cache_put(cache_key, result)
                    return result
        except Exception as e:
            logger.warning("ARIMA失败: %s", e)

        try:
            if HAS_SKLEARN and len(recent) >= 10:
                result = self._linear_regression(recent, current_balance, price_per_kwh)
                if result and result.get("confidence", 0) > 0.5:
                    self._cache_put(cache_key, result)
                    return result
        except Exception as e:
            logger.warning("线性回归失败: %s", e)

        result = self._simple_average(recent, current_balance, price_per_kwh)
        self._cache_put(cache_key, result)
        return result

    # ── 引擎 ──
    def _arima(self, data: List[Dict], current_balance: float,
               price_per_kwh: float) -> Optional[Dict]:
        if ARIMA is None or pd is None:
            return None
        df = pd.DataFrame(data)
        df["time"] = pd.to_datetime(df["time"])
        df = df.set_index("time")
        daily = df["balance"].resample("D").mean().ffill()
        if len(daily) < 7:
            return None

        model = ARIMA(daily, order=(1, 1, 0))
        fitted = model.fit()
        steps = min(PREDICTION_DAYS_AHEAD, 30)
        forecast = fitted.forecast(steps=steps)
        fv = forecast.values

        confidence = 0.5
        if len(daily) > 10:
            fitted_vals = fitted.fittedvalues
            skip = len(daily) - len(fitted_vals)
            actual = daily.iloc[skip:] if skip > 0 else daily
            if len(fitted_vals) == len(actual) and np.mean(np.abs(actual.values)) > 0:
                mae = np.mean(np.abs(fitted_vals.values - actual.values))
                confidence = max(0.0, min(1.0, 1.0 - mae / np.mean(actual.values)))

        last_date = daily.index[-1]
        forecast_data = [(last_date + datetime.timedelta(days=i + 1), fv[i])
                         for i in range(len(fv))]

        if len(fv) >= 2:
            slope, _ = np.polyfit(np.arange(len(fv)), fv, 1)
            if slope >= -MIN_TREND_SLOPE:
                # 预测趋势持平或上升（例如序列里混入充值跳变/长期空置），
                # 此时算不出可信的耗尽时间，交给线性回归/简单平均
                logger.debug("ARIMA 趋势不可用（斜率 %.4f 度/天），改用其他引擎", slope)
                return None
            days_left = current_balance / abs(slope)
        else:
            days_left = self._days_left_by_avg(data, current_balance)

        return self._enrich_result(days_left, "ARIMA", confidence,
                                   f"样本{len(daily)}天", forecast_data,
                                   current_balance, price_per_kwh)

    def _linear_regression(self, data: List[Dict], current_balance: float,
                           price_per_kwh: float) -> Optional[Dict]:
        if LinearRegression is None:
            return None
        times, balances = [], []
        for r in data:
            dt = time_utils.parse_flexible_time(r.get("time", ""))
            if dt:
                times.append(dt.timestamp())
                balances.append(float(r["balance"]))
        if len(times) < 2:
            return None

        elapsed_days = (np.array(times) - times[-1]) / 86400.0
        X = elapsed_days.reshape(-1, 1)
        y = np.array(balances)
        reg = LinearRegression().fit(X, y)
        slope = reg.coef_[0]

        y_pred = reg.predict(X)
        ss_res = np.sum((y - y_pred) ** 2)
        ss_tot = np.sum((y - np.mean(y)) ** 2)
        r2 = 1 - (ss_res / ss_tot) if ss_tot != 0 else 0
        confidence = max(0.0, min(1.0, r2))

        if slope >= -MIN_TREND_SLOPE:
            # 同上：回归斜率不足以支撑"多久用完"的推算，交给简单平均
            logger.debug("线性回归趋势不可用（斜率 %.4f 度/天），改用其他引擎", slope)
            return None
        days_left = current_balance / abs(slope)

        last_date = datetime.datetime.fromtimestamp(times[-1])
        forecast_data = [
            (last_date + datetime.timedelta(days=i),
             max(0.0, current_balance + slope * i))
            for i in range(1, PREDICTION_DAYS_AHEAD + 1)]

        return self._enrich_result(days_left, "LinearRegression", confidence,
                                   f"R²={r2:.2f}, 样本{len(times)}条",
                                   forecast_data, current_balance, price_per_kwh)

    def _simple_average(self, data: List[Dict], current_balance: float,
                        price_per_kwh: float) -> Dict:
        daily_avg = self._daily_avg(data)
        if not daily_avg:
            return self._enrich_result(None, "Fallback", 0.0, "缺少可用日均", None, current_balance, price_per_kwh)
        days_left = current_balance / daily_avg

        forecast_data = None
        last_dt = time_utils.parse_flexible_time(data[-1].get("time", ""))
        if last_dt:
            forecast_data = [
                (last_dt + datetime.timedelta(days=i),
                 max(0.0, current_balance - i * daily_avg))
                for i in range(1, PREDICTION_DAYS_AHEAD + 1)]

        return self._enrich_result(days_left, "SimpleAverage",
                                   round(min(0.7, 0.3 + len(data) * 0.02), 2),
                                   f"日均消耗{daily_avg:.2f}度/天",
                                   forecast_data, current_balance, price_per_kwh)

    def _fallback(self, data: List[Dict], current_balance: float,
                  reason: str, price_per_kwh: float) -> Dict:
        if len(data) >= 2:
            return self._simple_average(data, current_balance, price_per_kwh)
        return self._enrich_result(None, "Fallback", 0.0, reason, None,
                                   current_balance, price_per_kwh)

    # ── 辅助 ──
    def _enrich_result(self, days_left: float, engine: str, confidence: float,
                       note: str, forecast_data, current_balance: float,
                       price_per_kwh: float) -> Dict:
        """附加金额预测字段（所有引擎统一输出结构）"""
        daily_avg_kwh = (current_balance / days_left
                         if days_left is not None and days_left > 0 else None)
        est_monthly_kwh = round(daily_avg_kwh * 30, 1) if daily_avg_kwh is not None else None
        est_monthly_cost = round(est_monthly_kwh * price_per_kwh, 1) if est_monthly_kwh is not None else None
        est_14d_kwh = round(daily_avg_kwh * 14, 1) if daily_avg_kwh is not None else None
        est_14d_cost = round(est_14d_kwh * price_per_kwh, 1) if est_14d_kwh is not None else None

        return {
            "days_left": max(0.0, days_left) if days_left is not None else None,
            "engine": engine,
            "confidence": round(confidence, 2),
            "confidence_note": note,
            "forecast_data": forecast_data,
            "daily_avg_kwh": round(daily_avg_kwh, 2) if daily_avg_kwh is not None else None,
            "est_monthly_kwh": est_monthly_kwh,
            "est_monthly_cost": est_monthly_cost,
            "est_14d_kwh": est_14d_kwh,
            "est_14d_cost": est_14d_cost,
        }

    @staticmethod
    def _daily_avg(data: List[Dict]) -> float:
        """日均消耗：与主卡片同口径（充值感知 + 优先短跨度，避免长断层稀释速率）"""
        last = time_utils.parse_flexible_time(data[-1].get("time")) if data else None
        est = rate_estimate(data, [], today=last.date() if last else None)
        return est["occupied_avg"]

    @classmethod
    def _days_left_by_avg(cls, data: List[Dict], current_balance: float) -> float:
        avg = cls._daily_avg(data)
        return current_balance / avg if avg else None

    @staticmethod
    def _cache_key(data: List[Dict], balance: float, price: float) -> str:
        key = {
            "window": [(r.get("time"), r.get("balance")) for r in data[-PREDICTION_HISTORY_LIMIT:]],
            "balance": round(balance, 2),
            "count": len(data),
            "price": price,
        }
        return hashlib.md5(json.dumps(key, sort_keys=True, ensure_ascii=False)
                           .encode()).hexdigest()

    def _cache_put(self, key: str, value: Dict):
        if len(self._cache) >= self.CACHE_MAX_ENTRIES:
            self._cache.clear()      # 简单粗暴但足够：旧的预测结果没有保留价值
        self._cache[key] = value

    def clear_cache(self):
        self._cache.clear()
