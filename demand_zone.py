from dataclasses import dataclass, asdict
from typing import List, Optional, Dict
from datetime import datetime, timedelta


@dataclass
class DemandZone:
    symbol: str
    timeframe: str
    zone_low: float
    zone_high: float
    base_start: str
    base_end: str
    impulse_end: str
    impulse_height: float
    tests: int
    status: str
    measured_move_target: float
    previous_resistance: Optional[float]
    strength_score: float
    current_price: float
    analysis: str = ""

    def to_dict(self):
        return asdict(self)


class DemandZoneDetector:
    def __init__(self):
        self.min_base_candles = 3
        self.max_base_candles = 12
        self.impulse_multiplier = 1.8
        self.max_lookback_days = 90
        self.zone_tolerance_pct = 0.003

    def detect(self, candles: List[Dict], symbol: str, timeframe: str) -> List[DemandZone]:
        if not candles or len(candles) < 30:
            return []

        candles = sorted(candles, key=lambda x: x["datetime"])

        last_dt = self._to_dt(candles[-1]["datetime"])
        cutoff = last_dt - timedelta(days=self.max_lookback_days)
        candles = [c for c in candles if self._to_dt(c["datetime"]) >= cutoff]

        if len(candles) < 20:
            return []

        zones = []
        i = self.min_base_candles

        while i < len(candles) - 5:
            for base_len in range(self.min_base_candles, self.max_base_candles + 1):
                start_idx = i - base_len + 1
                if start_idx < 0:
                    continue

                base = candles[start_idx : i + 1]
                base_high = max(c["high"] for c in base)
                base_low = min(c["low"] for c in base)
                base_range = base_high - base_low
                bodies = [abs(c["close"] - c["open"]) for c in base]
                avg_body = sum(bodies) / len(bodies) if bodies else 0

                if avg_body == 0 or base_range > avg_body * 4.5:
                    continue

                impulse_end_idx = None
                impulse_high = base_high

                for j in range(i + 1, min(i + 8, len(candles))):
                    candle = candles[j]
                    body = candle["close"] - candle["open"]
                    recent = candles[max(0, j - 10) : j]
                    recent_bodies = [abs(c["close"] - c["open"]) for c in recent]
                    avg_recent = sum(recent_bodies) / len(recent_bodies) if recent_bodies else 0

                    if avg_recent > 0 and body > avg_recent * self.impulse_multiplier and candle["close"] > base_high:
                        impulse_end_idx = j
                        impulse_high = max(impulse_high, candle["high"])
                        break

                if impulse_end_idx is None:
                    continue

                zone_low = float(base_low)
                zone_high = float(base_high)
                impulse_height = float(impulse_high - zone_high)
                tests = self._count_tests(candles, impulse_end_idx + 1, zone_low, zone_high)
                status = self._get_status(tests)
                measured_target = zone_high + impulse_height
                current_price = float(candles[-1]["close"])
                prev_res = self._find_previous_resistance(candles, current_price)
                strength = self._calculate_strength(impulse_height, zone_high - zone_low, tests)
                analysis = self._generate_analysis(status, strength, current_price, zone_high)

                zone = DemandZone(
                    symbol=symbol,
                    timeframe=timeframe,
                    zone_low=round(zone_low, 2),
                    zone_high=round(zone_high, 2),
                    base_start=str(base[0]["datetime"]),
                    base_end=str(base[-1]["datetime"]),
                    impulse_end=str(candles[impulse_end_idx]["datetime"]),
                    impulse_height=round(impulse_height, 2),
                    tests=tests,
                    status=status,
                    measured_move_target=round(measured_target, 2),
                    previous_resistance=round(prev_res, 2) if prev_res else None,
                    strength_score=round(strength, 2),
                    current_price=round(current_price, 2),
                    analysis=analysis,
                )
                zones.append(zone)
                break
            i += 1

        return self._filter_best_zones(zones)

    def _to_dt(self, val):
        if isinstance(val, datetime):
            return val
        return datetime.fromisoformat(str(val).replace("Z", ""))

    def _count_tests(self, candles, start_idx, zone_low, zone_high):
        tests = 0
        in_zone = False
        tolerance = zone_high * self.zone_tolerance_pct
        for i in range(start_idx, len(candles)):
            c = candles[i]
            touched = (c["low"] <= zone_high + tolerance) and (c["high"] >= zone_low - tolerance)
            if touched and not in_zone:
                if c["close"] > zone_high - tolerance:
                    tests += 1
                in_zone = True
            elif not touched:
                in_zone = False
        return tests

    def _get_status(self, tests):
        if tests == 0: return "Fresh"
        if tests == 1: return "Tested 1x"
        if tests == 2: return "Tested 2x"
        return "Weak"

    def _find_previous_resistance(self, candles, current_price):
        for i in range(len(candles) - 3, 5, -1):
            h = candles[i]["high"]
            if h > current_price and h > candles[i-1]["high"] and h > candles[i+1]["high"]:
                return float(h)
        return None

    def _calculate_strength(self, impulse_height, zone_height, tests):
        if zone_height <= 0: return 0.0
        return max((impulse_height / zone_height) * 10 - tests * 1.5, 0.0)

    def _generate_analysis(self, status, strength, current, zone_high):
        distance_pct = ((current - zone_high) / zone_high) * 100 if zone_high > 0 else 0
        if status == "Fresh":
            base = "Fresh demand zone with clean impulsive departure."
        elif status == "Tested 1x":
            base = "Demand zone that has been tested once and held."
        elif status == "Tested 2x":
            base = "Zone has been tested twice. Still valid but conviction is lower."
        else:
            base = "Zone has been tested multiple times. Strength is significantly reduced."

        quality = "High quality long setup." if strength >= 8 else ("Decent long setup." if strength >= 6 else "Lower conviction setup. Size accordingly.")
        distance_note = " Price is still very close to the zone." if distance_pct < 1.5 else (" Price has moved somewhat away from the zone." if distance_pct > 5 else "")
        return f"{base}{distance_note} {quality}"

    def _filter_best_zones(self, zones):
        if not zones: return []
        zones = sorted(zones, key=lambda z: (z.strength_score, z.impulse_end), reverse=True)
        filtered = []
        for z in zones:
            if not any(abs(z.zone_low - e.zone_low) / max(z.zone_low, 1) < 0.015 for e in filtered):
                filtered.append(z)
        return filtered[:6]
