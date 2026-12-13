"""Public-information, receding-horizon shop planning for independent regulation 20."""
from collections import Counter
from dataclasses import dataclass
from functools import lru_cache
from .operations import Operations
from .roster import MODE, decode, _coverage

VICTORIA = "victoriaShip"
JESS = "涤火杰西卡"
CARRY = "水灯心"


@dataclass(frozen=True)
class Style:
    level: float = 1.
    hunt: float = 1.
    bridge: float = 1.
    cash: int = 3
    gear: float = 1.
    band: str = "band_harold"
    depth: int = 4
    equip: bool = False
    shape: bool = False
    focus: bool = False
    invest: bool = False


STYLES = {"adaptive": Style(), "hold": Style(.75, 1.4, 1.3, 5),
          "fast": Style(1.4, 1., .6, 4), "secure": Style(1., 1., 1., 4, 1.2, "band_sarkazb"),
          "mixed": Style(.95, .9, 2., 5, .8), "rush4": Style(1.12,1.6,.6,6,1.25)}
STYLES.update({
    "armory": Style(.85,1.25,1.,5,1.3,equip=True),
    "lanes": Style(.85,1.25,1.,5,1.3,shape=True),
    "carry": Style(.85,1.25,1.,5,1.3,equip=True,focus=True),
    "flex": Style(.85,1.25,1.,5,1.3,equip=True,focus=True,shape=True),
    "capital": Style(.85,1.25,1.,5,1.3,equip=True,focus=True,invest=True),
    "repeat": Style(.85,1.25,1.,5,1.3,"band_prepfin",equip=True,focus=True,invest=True),
    "workshop": Style(.85,1.25,1.,5,1.3,"band_victoria",equip=True,focus=True,invest=True),
    "boost": Style(1.1,1.4,.6,5,1.2,equip=True,focus=True,invest=True,shape=True),
})


def branch(turn, life, members, names, layers, backup, style):
    if not style.bridge:
        return "叠层"
    if turn <= 4:
        return "铺场"
    if turn <= 10 and (members < 3 or life <= 10 and CARRY not in names):
        return "保血"
    if turn >= 8 and (JESS not in names or CARRY not in names):
        if backup >= 2 and (turn >= 10 or life <= 12) and layers < 95:
            return "奥术混编"
        return "追核心"
    return "叠层" if turn < 12 else "决战"


def forecast(turn, level, price, money, income, prices, probabilities, deficit, danger, style):
    """Compare spending envelopes by backward induction, branching on a useful draw.

    probabilities[level] is a one-shop hit rate estimated from eligible copy weights.
    The returned values are utilities, not probabilities of clearing the game.
    """
    horizon = min(14, turn+style.depth-1)

    @lru_cache(None)
    def visit(t, lv, cost, missing):
        funds = money if t == turn else income[t]
        choices = {}
        for action in ("levelUp","refresh","buy"):
            up = action == "levelUp"
            if up and (lv >= 6 or funds < cost or t >= 14):
                continue
            next_lv = lv + up
            available = funds - cost*up
            if action == "refresh" and available < 4:
                continue
            rolls = min(6, max(0,available-3)) if action == "refresh" else 0
            # An upgrade unlocks future levels, but doesn't replace the visible shop.
            draws = rolls + int(t != turn and available >= 3)
            hit = 1-(1-probabilities[lv])**draws if missing else 0.
            future_cost = (prices[next_lv-1] if next_lv < 6 else 0) if up else cost
            future_cost = max(0,future_cost-1)
            gain = style.hunt*(7 + min(5,14-t)) if missing else 0.
            value = style.level * (0,0,2.1,4.1,7.4,8.6,9.6)[next_lv]
            value += (.66 if danger and t==turn else .34)*min(available-rolls,8)
            value += hit*gain
            if t < horizon:
                miss = max(visit(t+1,next_lv,future_cost,missing).values())
                success = max(visit(t+1,next_lv,future_cost,max(0,missing-1)).values()) if hit else miss
                value += .9*(miss+hit*(success-miss))
            choices[action] = value
        return choices
    return visit(turn, level, int(price or 0), deficit)


class Rolling(Operations):
    def __init__(self, catalog, tables, stage, line):
        super().__init__(catalog,tables,stage,"pivot")
        self.line = line
        self.style = STYLES[line]
        self.band = self.style.band
        self.rules = tables["config"]["modes"][MODE]
        self.route = ""
        self.plan = {}
        self.history = []
        self.turn = None
        self.cache = {}
        self.probabilities = {}
        self.upper = Counter(map(tuple,tables["stages"][stage]["groundPaths"].get("12,10->9,2",())))
        self.names = {k:v["name"] for k,v in self.cards.items()}

    def act(self, view):
        s = view.state
        if self.turn != s["round"]:
            self.turn = s["round"]
            self.history = []
            self.cache = {}
            self.plan = {}
            self.placements = 0
            self.repeated = False
            self.fit.cache_clear()
        field = [p["id"] for p in s["board"].values() if p and p["id"] in self.units]
        self.owned = Counter(self.names[k] for k in field)
        self.members = len({self.names[k] for k in field if VICTORIA in self.bonds[k]})
        backup = len({k for k in field if "arcaneShip" in self.bonds[k]})
        self.route = branch(self.turn,s["lp"],self.members,self.owned,self.layers.get(VICTORIA,0),backup,self.style)
        if not self.history or self.route != self.history[-1]:
            self.history.append(self.route)
        idx = super().act(view)
        if self.style.invest and view.actions[idx] == '["end"]' and self.steps < 38:
            idx = self.spend_items(view,idx)
        if view.actions[idx] == '["end"]' and self.steps < 38 and self.style.shape and self.placements<3:
            self.placements += 1
            idx = self.reposition(view,idx)
        if view.actions[idx] == '["end"]':
            self.notes[self.turn].update(route=self.route, changes=self.history.copy(), forecast=self.plan)
        return idx

    def spend_items(self, view, end):
        s = view.state
        field = {"board/"+k:p for k,p in s["board"].items() if p and p["id"] in self.units}
        available = {f"{z}/{i}":p["id"] for z in ("hand","temp") for i,p in enumerate(s[z]) if p}
        best = (0.,end)
        for i,label in enumerate(view.actions):
            cmd,*args = decode(label)
            if cmd=="repeatTrait" and not self.repeated and args[0] in field:
                k = field[args[0]]["id"]
                value = {JESS:12, "维娜·维多利亚":7, "慕斯":3,"Miss.Christine":3,"卡达":1}.get(self.names[k],0)
                if value:
                    best = max(best,(value*(1+self.units[k].golden),i))
            if cmd not in ("useItem","equip") or args[0] not in available or args[1] not in field:
                continue
            item, piece = available[args[0]], field[args[1]]
            k = piece["id"]
            main = self.bonds[k][:1] == (VICTORIA,)
            if cmd=="useItem":
                name = self.items[item]["name"]
                if name in ("投机骰子","信标") or (name=="定期存折" and self.turn<10):
                    continue
                if name in ("博士投影","拟态物质") and self.units[k].golden:
                    continue
                best = max(best,(30+main*20+self.rating(k),i))
            elif len(args)==3 and self.turn>=8 and len(piece["items"])==2:
                old = piece["items"][int(args[2].split("/")[-1])]
                gain = self.gear_gain(item,self.units[k])-self.gear_gain(old["id"],self.units[k])
                if gain>1.5:
                    best = max(best,(gain*(1+main),i))
        if view.actions[best[1]].startswith('["repeatTrait"'):
            self.repeated = True
        return best[1]

    def _fit(self, ident, r, c, direction, boss, lower_only):
        base = super()._fit(ident,r,c,direction,boss,lower_only)
        if not self.style.shape or boss:
            return base
        wave = self.tables["waves"][self.rules["rounds"][str(self.round)]["template"]]
        routes = wave["routes"]
        spawns = wave["spawns"]
        lower = sum(x["count"] for x in spawns if routes[x["routeIndex"]]["start"][0]==9)
        share = lower/max(1,sum(x["count"] for x in spawns))
        reach = _coverage(self.units[ident],r,c,direction)
        a,b = (sum(path[t] for t in reach) for path in (self.lower,self.upper))
        return .48*base + (share*a+(1-share)*b+.28*min(a,b))/max(1,len(reach)**.4)

    def reposition(self, view, end):
        board = {"board/"+k:p for k,p in view.state["board"].items() if p and p["id"] in self.units}
        places = {k:tuple(map(int,k[6:].split(","))) for k in board}
        def power(k,tile,d):
            p = board[k]
            if self.units[p["id"]].damage == "heal":
                cells = _coverage(self.units[p["id"]],*tile,d)
                return .6*sum(t in cells for t in places.values())
            factor = 1+.45*self.units[p["id"]].golden+.25*len(p["items"])
            if self.names[p["id"]] in (JESS,CARRY,"逻各斯","维娜·维多利亚"):
                factor *= 1.5
            return factor*self.fit(p["id"],*tile,d,self.round>=14,self.round<=3)
        old = {k:power(k,places[k],p["dir"]) for k,p in board.items()}
        best,choice = .55,end
        for i,label in enumerate(view.actions):
            if not label.startswith('["move","board/'):
                continue
            _,src,dest,*dirs = decode(label)
            if src not in board or dest["area"]!="board":
                continue
            tile = dest["row"],dest["col"]
            target = f"board/{tile[0]},{tile[1]}"
            gain = power(src,tile,dirs[0])-old[src]
            if target in board and src != target:
                gain += power(target,places[src],board[target]["dir"])-old[target]
            elif target not in board and target[6:] in view.state["board"]:
                continue
            if gain>best:
                best,choice = gain,i
        return choice

    def rating(self, key):
        score = super().rating(key)
        name = self.names[key]
        if self.route in ("保血","铺场","奥术混编"):
            if name in ("卡达","陨星","拉普兰德","艾雅法拉","灵知","空弦","承曦格雷伊"):
                score += 2*self.style.bridge
            if self.route=="奥术混编" and "arcaneShip" in self.bonds[key]:
                score += 2.8*self.style.bridge
        if name in (JESS,CARRY):
            score += 2.5
        if name == "哈洛德":
            score += 2.5
        if name == "凯瑟琳" and not self.units[key].golden:
            score -= 1
        if self.style.focus:
            score += {CARRY:4, "哈洛德":3, "维娜·维多利亚":3, "慕斯":-1, "白铁":-2,
                      "卡达":1.5, "凯瑟琳":-1, "地灵":1.8}.get(name,0)
        return score

    def gear_gain(self, ident, unit):
        gain = super().gear_gain(ident,unit)
        if self.style.equip and gain:
            gain += {"源石溶剂":-4,"不屈弹射器":-3,"加速维式重锤":4,"灵巧涡轮手套":3,
                     "多功能补剂":3,"汲取者之喙":2,"叙拉古正装":2,"卫戍推荐信":2.5,
                     "瓶装烈性反应":-1,"动能加速器":3,"终极维式重锤":5}.get(self.items[ident]["name"],0)
            gain = max(.01,gain)
        return gain

    def odds(self, missing):
        if missing not in self.probabilities:
            weights = self.economy["poolCopies"]
            active = [k for k in self.units if not self.units[k].golden and self.cards[k].get("visible")]
            rates = [0.]
            for lv in range(1,7):
                total = good = 0
                for k in active:
                    tier = self.units[k].tier
                    if tier <= lv:
                        n = weights[str(tier)]
                        total += n
                        if self.names[k] in missing:
                            good += n
                rates.append(1-(1-good/max(1,total))**self.rules["shopSlots"][str(lv)]["chess"])
            self.probabilities[missing] = rates
        return self.probabilities[missing]

    def manage(self, s, field, bench, offers, basic, counts, strength, sale, merge):
        if merge is not None:
            return merge
        if self.style.invest:
            for k,entries in offers.items():
                if k not in self.items:
                    continue
                name = self.items[k]["name"]
                if (name in ("简易通讯机","拟态物质","博士投影","人事部文档","寻呼模块","人事部记录")
                        or name=="精打细算玩偶" and self.round<=9
                        or name=="见钱眼开玩偶" and self.round<14):
                    return entries[0][0]
        missing = tuple(n for n in (JESS,CARRY,"哈洛德") if not self.owned[n])
        if self.style.focus and self.round >= 6:
            priority = [(self.rating(k),entry[0][0]) for k,entry in offers.items()
                        if k in self.units and self.names[k] in missing]
            if priority:
                return max(priority)[1]
        shop, funds = s["shop"], s["funds"]
        lv = shop["level"]
        danger = s["lp"] <= 11 or len(field)<min(self.round+1,6)
        token = (lv,shop["upgradePrice"],funds,missing,danger)
        if token not in self.cache:
            self.cache[token] = forecast(self.round,lv,shop["upgradePrice"],funds,
                                        self.economy["income"],self.rules["upgradePrices"],
                                        self.odds(missing),len(missing),danger,self.style)
        estimates = self.cache[token]
        action = max(estimates,key=estimates.get)
        if "levelUp" in basic or not self.plan:
            self.plan = {k:round(v,2) for k,v in estimates.items()}
        # Sell expendable bench pieces to complete a visible purchase; never liquidate the core.
        liquidation = sale[1] is not None and sale[0] > -11 and self.sales < self.style.cash
        for slot in shop["slots"]:
            if not slot or slot.get("sold") or slot.get("id") not in self.units:
                continue
            k = slot["id"]
            name = self.names[k]
            important = name in missing or (counts[k] >= 2 and VICTORIA in self.bonds[k])
            if important and k not in offers and funds < self.units[k].price and self.round >= 4:
                if liquidation and len(bench) >= self.units[k].price-funds:
                    self.sales += 1
                    return sale[1]
                if not shop["frozen"] and "freeze" in basic and self.round < 14:
                    return basic["freeze"]
        if s["hand"].count(None) <= 1 and liquidation:
            self.sales += 1
            return sale[1]
        bare = sum(not any(p["items"]) and VICTORIA in self.bonds[p["id"]] for p in field.values())
        best = (0.,None)
        for k, entries in offers.items():
            cost = entries[0][1]
            if k in self.units:
                worth = self.rating(k)
                if len(field) >= self.catalog.deploy_cap:
                    worth = max(worth-strength[l]+self.delta(k,p["id"]) for l,p in field.items())
                if counts[k] and self.round < 14:
                    worth = max(worth,(.4 if VICTORIA in self.bonds[k] else .13)*self.rating(k))
                if self.names[k] in missing:
                    worth += 6.
                if VICTORIA in self.bonds[k] and not self.owned[self.names[k]] and self.members < 6:
                    worth += 2.
            else:
                worth = max((self.gear_gain(k,self.units[p["id"]]) for p in field.values()
                             if len(p["items"])<2),default=0)
                if bare and worth and self.round >= 4:
                    worth += self.style.gear*(min(4,bare*1.2)+2*("重锤" in self.items[k]["name"]))
            score = worth - .35*cost
            if score > best[0]:
                best = score, entries[0][0]
        if "levelUp" in basic and lv < 6 and self.round>=self.schedule[lv-1] and len(field)>=4:
            if action=="levelUp" and (best[0]<6 or self.round>self.schedule[lv-1] and best[0]<10):
                return basic["levelUp"]
        if best[0] > (.9 if action=="refresh" else .2):
            return best[1]
        if not shop["frozen"] and "refresh" in basic and self.refreshes < 8:
            if shop["freeRefreshes"] or funds >= (4 if lv>=4 else 3):
                self.refreshes += 1
                return basic["refresh"]
            if liquidation and lv>=4 and missing and len(bench)>=4-funds:
                self.sales += 1
                return sale[1]
        return None
