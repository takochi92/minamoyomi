// マイノート。登録なしは端末保存、設定済みのアカウントでは本人だけに同期。
(function () {
  var ROOT = window.SITE_ROOT || "";
  var Account = window.TeiNoteAccount, Model = window.TeiNoteModel;
  var D = Account.data(), savedD = Model.copy(D), okStore = true, identityEpoch = 0;
  function save() {
    try { D = Account.save(savedD, D); savedD = Model.copy(D); okStore = true; } catch (e) { okStore = false; }
    document.querySelectorAll("[data-store-warn]").forEach(function (el) { el.hidden = okStore; });
  }
  function storageLabel() { return Account.state().user ? 'このアカウントに同期' : 'この端末だけに保存'; }
  function esc(s) { return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) { return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]; }); }
  // 選手名の字間スペース（「江 口 晃 生」）を詰める。リンク文字だけ。2026-12-28
  function tight(s) { return String(s == null ? "" : s).replace(/([一-龥々〆ヵヶぁ-んァ-ヶー])[ 　]+(?=[一-龥々〆ヵヶぁ-んァ-ヶー])/g, "$1"); }
  function yen(n) { return (n < 0 ? "-" : "") + "¥" + Math.abs(Math.round(n)).toLocaleString("ja-JP"); }
  function num(v) { var n = parseInt(String(v || "").replace(/[^\d]/g, ""), 10); return isNaN(n) ? 0 : n; }
  function today() { var n = new Date(Date.now() + (new Date().getTimezoneOffset() + 540) * 60000); return n.getFullYear() + ("0" + (n.getMonth() + 1)).slice(-2) + ("0" + n.getDate()).slice(-2); }
  function jd(d) { return d ? (+d.slice(4, 6)) + "/" + (+d.slice(6, 8)) : ""; }
  function debounce(fn, ms) { var t; return function () { var a = arguments, s = this; clearTimeout(t); t = setTimeout(function () { fn.apply(s, a); }, ms); }; }
  var warn = '<p class="sub" data-store-warn hidden style="color:var(--accent)">このブラウザでは保存できませんでした（プライベートモードなど）。</p>';

  function memoBox(kind, key, label, extra) {
    var cur = (kind === "racer" ? D.racer[key] : D.motor[key]) || {};
    return '<label class="nb-memo"><span class="sub">' + esc(label) + '</span><textarea rows="2" data-kind="' + kind + '" data-key="' + esc(key) + '" data-extra="' + esc(JSON.stringify(extra || {})) + '" placeholder="気づいたことを書いておく（例：ターンが流れる、伸びがいい）">' + esc(cur.text || "") + "</textarea></label>";
  }
  function bindMemos(root) {
    root.querySelectorAll("textarea[data-kind]").forEach(function (ta) {
      ta.addEventListener("input", function () {
        var kind = ta.dataset.kind, key = ta.dataset.key, ex = {};
        try { ex = JSON.parse(ta.dataset.extra || "{}"); } catch (e) { }
        var box = kind === "racer" ? D.racer : D.motor, v = ta.value.trim();
        if (v) { box[key] = Object.assign({}, box[key] || {}, ex, { text: v, t: today() }); }
        else if (kind === 'motor' && box[key] && box[key].favorite) { delete box[key].text; }
        else { delete box[key]; }
        save(); marks();
      });
    });
  }

  // 出走表の名前の横に「メモ」印
  function marks() {
    document.querySelectorAll("tr[data-toban]").forEach(function (tr) {
      var fv = !!D.fav[tr.dataset.toban], c1 = tr.children[1], st = c1 && c1.querySelector(".fav-mark");
      tr.classList.toggle("is-fav", fv);
      if (fv && c1 && !st) c1.insertAdjacentHTML("afterbegin", '<span class="fav-mark" title="お気に入り">★</span>');
      if (!fv && st) st.remove();
      var has = (D.racer[tr.dataset.toban] || {}).text || (D.motor[tr.dataset.motor] || {}).text;
      var cell = tr.children[1], m = cell && cell.querySelector(".nb-mark");
      if (has && cell && !m) { cell.insertAdjacentHTML("beforeend", ' <a class="pill nb-mark" href="#mynote">メモ</a>'); }
      if (!has && m) m.remove();
    });
  }

  function betRow(b, withRace) {
    var pl = (b.ret || 0) - (b.inv || 0);
    return '<tr data-id="' + b.id + '"><td class="num">' + jd(b.date) + "</td>" + (withRace ? "<td>" + esc(b.venue || "") + (b.rno ? " " + b.rno + "R" : "") + "</td>" : "") +
      "<td>" + esc([b.venue ? b.venue + (b.rno ? " " + b.rno + "R" : "") : "", b.memo || ""].filter(Boolean).join(" ")) + '</td><td class="r num">' + yen(b.inv || 0) + '</td><td class="r"><input class="nb-ret num" inputmode="numeric" value="' + (b.ret || "") + '" placeholder="0" aria-label="払戻"></td>' +
      '<td class="r num ' + (pl > 0 ? "plus" : pl < 0 ? "minus" : "") + '">' + yen(pl) + '</td><td class="r"><button class="nb-del" type="button" aria-label="削除">×</button></td></tr>';
  }
  function bindBetRows(root, after) {
    root.querySelectorAll("tr[data-id]").forEach(function (tr) {
      var b = D.bets.filter(function (x) { return x.id === tr.dataset.id; })[0];
      if (!b) return;
      tr.querySelector(".nb-ret").addEventListener("change", function (ev) { b.ret = num(ev.target.value); save(); after(); });
      tr.querySelector(".nb-del").addEventListener("click", function () { D.bets = D.bets.filter(function (x) { return x !== b; }); save(); after(); });
    });
  }
  function addBet(o) { o.id = Date.now().toString(36) + Math.random().toString(36).slice(2, 6); D.bets.push(o); save(); }

  // ---- レースページ
  function racePanel(el) {
    var ds = el.dataset;
    function draw() {
      var mine = D.bets.filter(function (b) { return b.date === ds.date && b.jcd === ds.jcd && +b.rno === +ds.rno; });
      var boats = Array.prototype.map.call(document.querySelectorAll("tr[data-toban]"), function (tr) { return tr.dataset; });
      var memo = boats.map(function (b) {
        var mno = (b.motor || "").split("-")[1];
        return '<details class="nb-boat"' + ((D.racer[b.toban] || {}).text ? " open" : "") + '><summary><span class="bt b' + b.frame + '">' + b.frame + "</span> " + esc(b.name) + (mno ? ' <span class="sub">' + mno + "号機</span>" : "") + "</summary>" +
          memoBox("racer", b.toban, "選手メモ（" + b.name + "）", { name: b.name }) +
          ((D.motor[b.motor] || {}).text ? '<p class="sub nb-mref">' + esc(mno) + "号機のメモ：" + esc(D.motor[b.motor].text) + "</p>" : "") + "</details>";
      }).join("");
      el.innerHTML = '<h2>選手メモ <small>' + storageLabel() + '・<a href="' + ROOT + 'mynote">マイノートへ</a></small></h2>' + warn +
        (memo ? memo + '<p class="sub" style="margin:0">モーターのメモは<a href="' + ROOT + 'motor">モーター一覧</a>で書けます。</p>' : "");
      bindMemos(el); marks();
    }
    el.hidden = false; draw();
  }

  // ---- 選手ページ
  function racerPanel(el) {
    el.innerHTML = '<h2>選手メモ <small>' + storageLabel() + '・<a href="' + ROOT + 'mynote">一覧へ</a></small></h2>' + warn + memoBox("racer", el.dataset.toban, "", { name: el.dataset.name });
    el.hidden = false; bindMemos(el);
  }

  // ---- マイノート（一覧）
  function notePage(el) {
    var selected = {};
    function picker(id, title, items, link, empty) {
      if (!items.some(function (x) { return x.key === selected[id]; })) selected[id] = '';
      return '<section class="panel nb-picker" data-picker="' + id + '"><h2>' + title + ' <small>' + items.length + '件</small></h2>' + link +
        (items.length ? '<label class="nb-pick-label">' + title + 'を選ぶ<select data-note-pick="' + id + '"><option value="">選択してください</option>' +
          items.map(function (x) { return '<option value="' + esc(x.key) + '"' + (selected[id] === x.key ? ' selected' : '') + '>' + esc(x.name) + '</option>'; }).join('') + '</select></label><div class="nb-picked"></div>' : '<p class="sub">' + empty + '</p>') + '</section>';
    }
    var venues = {};
    try { venues = JSON.parse(el.dataset.venues || "{}"); } catch (e) { }
    function sum(list) { var i = 0, r = 0; list.forEach(function (b) { i += b.inv || 0; r += b.ret || 0; }); return { inv: i, ret: r, pl: r - i, roi: i ? r / i : null, n: list.length }; }
    function tiles(s, label) {
      return '<div class="nb-tiles"><div><small>' + label + '購入</small><b class="num">' + yen(s.inv) + '</b></div><div><small>払戻</small><b class="num">' + yen(s.ret) + '</b></div><div><small>収支</small><b class="num ' + (s.pl > 0 ? "plus" : s.pl < 0 ? "minus" : "") + '">' + yen(s.pl) + '</b></div><div><small>回収率</small><b class="num">' + (s.roi == null ? "-" : Math.round(s.roi * 100) + "%") + "</b></div></div>";
    }
    var curYm = el.dataset.viewMonth || today().slice(0, 6), sel = el.dataset.viewDay || "";
    var slugs = {};
    try { slugs = JSON.parse(el.dataset.slugs || "{}"); } catch (e) { }
    function shiftYm(ym, k) { var y = +ym.slice(0, 4), m = +ym.slice(4) - 1 + k; y += Math.floor(m / 12); m = ((m % 12) + 12) % 12; return y + ("0" + (m + 1)).slice(-2); }
    function short(n) { var a = Math.abs(n); return (n > 0 ? "+" : n < 0 ? "-" : "") + (a >= 10000 ? (a / 10000).toFixed(a >= 100000 ? 0 : 1) + "万" : a.toLocaleString("ja-JP")); }
    function calendar(ym, bets) {
      var y = +ym.slice(0, 4), m = +ym.slice(4), first = new Date(y, m - 1, 1).getDay(), days = new Date(y, m, 0).getDate();
      var byD = {};
      bets.forEach(function (b) { if ((b.date || "").slice(0, 6) === ym) (byD[b.date] = byD[b.date] || []).push(b); });
      var h = ["日", "月", "火", "水", "木", "金", "土"].map(function (w, i) { return '<div class="cal-h' + (i === 0 ? " sun" : i === 6 ? " sat" : "") + '">' + w + "</div>"; }).join("");
      for (var i = 0; i < first; i++) h += '<div class="cal-d empty"></div>';
      var td = today();
      for (var d = 1; d <= days; d++) {
        var key = ym + ("0" + d).slice(-2), L = byD[key], s = L ? sum(L) : null;
        h += '<button type="button" class="cal-d' + (key === sel ? " on" : "") + (key === td ? " today" : "") + (s ? (s.pl > 0 ? " win" : s.pl < 0 ? " lose" : " even") : "") + '" data-day="' + key + '"><span class="cal-n">' + d + "</span>" +
          (s ? '<span class="cal-v num">' + short(s.pl) + "</span>" : "") + "</button>";
      }
      return '<div class="cal">' + h + "</div>";
    }
    function draw() {
      el.dataset.viewMonth = curYm; el.dataset.viewDay = sel;
      var ym = curYm, thisYm = today().slice(0, 6);
      var bets = D.bets.slice().sort(function (a, b) { return (b.date + ("0" + (b.rno || 0)).slice(-2)).localeCompare(a.date + ("0" + (a.rno || 0)).slice(-2)); });
      var month = bets.filter(function (b) { return (b.date || "").slice(0, 6) === ym; });
      var sm = sum(month), sa = sum(bets);
      var bud = "";
      if (D.budget && ym === thisYm) {
        var left = D.budget - sm.inv;
        bud = '<p class="' + (left < 0 ? "nb-over" : "sub") + '" style="margin:0">今月の予算 ' + yen(D.budget) + "：" + (left >= 0 ? "残り " + yen(left) : yen(-left) + " オーバーしています。今月はここまでにしましょう。") + "</p>";
      }
      var byM = {};
      bets.forEach(function (b) { var k = (b.date || "").slice(0, 6); (byM[k] = byM[k] || []).push(b); });
      var mrows = Object.keys(byM).sort().reverse().map(function (k) { var s = sum(byM[k]); return "<tr><td>" + (+k.slice(0, 4)) + "年" + (+k.slice(4)) + '月</td><td class="r num">' + s.n + '</td><td class="r num">' + yen(s.inv) + '</td><td class="r num">' + yen(s.ret) + '</td><td class="r num ' + (s.pl > 0 ? "plus" : s.pl < 0 ? "minus" : "") + '">' + yen(s.pl) + '</td><td class="r num">' + (s.roi == null ? "-" : Math.round(s.roi * 100) + "%") + "</td></tr>"; }).join("");
      var motorKeys = Object.keys(D.motor).sort();
      function motorItem(k) { var m = D.motor[k], j = m.jcd || k.split('-')[0], no = m.no || k.split('-')[1]; return {key:k,name:(m.venue || venues[j] || j) + ' ' + no + '号機',href:slugs[j] ? ROOT + 'venue/' + slugs[j] + '-motor#m' + encodeURIComponent(no) : '',extra:{jcd:j,no:no,venue:m.venue || venues[j] || ''}}; }
      var picks = {
        racer: Object.keys(D.racer).map(function (t) { return {key:t,name:D.racer[t].name || t,href:ROOT + 'racer/' + encodeURIComponent(t)}; }),
        motor: motorKeys.filter(function (k) { return !!D.motor[k].text; }).map(motorItem),
        fav: Object.keys(D.fav).map(function (t) { return {key:t,name:D.fav[t].name || t,href:ROOT + 'racer/' + encodeURIComponent(t)}; }),
        motorFav: motorKeys.filter(function (k) { return !!D.motor[k].favorite; }).map(motorItem)
      };
      var vopt = Object.keys(venues).sort().map(function (j) { return '<option value="' + j + '">' + esc(venues[j]) + "</option>"; }).join("");
      var list = sel ? bets.filter(function (b) { return b.date === sel; }) : month;
      var listTitle = sel ? jd(sel) + "の記録" : (+ym.slice(4)) + "月の記録";
      var dflt = (sel || (ym === thisYm ? today() : ym + "01")).replace(/(\d{4})(\d{2})(\d{2})/, "$1-$2-$3");
      el.innerHTML = warn +
        '<section class="panel" style="display:grid;gap:10px"><div class="cal-nav"><button type="button" class="cal-prev" aria-label="前の月">‹</button><h2>' + (+ym.slice(0, 4)) + "年" + (+ym.slice(4)) + '月の収支</h2><button type="button" class="cal-next" aria-label="次の月">›</button></div>' +
        tiles(sm, "") + bud + calendar(ym, bets) +
        '<h3 class="sub" style="margin:4px 0 0">' + listTitle + (sel ? ' <button type="button" class="cal-all">月の全部を見る</button>' : "") + "</h3>" +
        (list.length ? '<div class="tbl-wrap"><table class="nb-tbl"><thead><tr><th>日</th><th>メモ</th><th class="r">購入</th><th class="r">払戻</th><th class="r">収支</th><th></th></tr></thead><tbody>' + list.map(function (b) { return betRow(b, false); }).join("") + "</tbody></table></div>" : '<p class="sub" style="margin:0">記録はありません。下の欄に、その日の購入と払戻の合計を入れてください（1日1行で十分です）。</p>') +
        '<div class="nb-add"><input type="date" class="nb-date" value="' + dflt + '"><input class="nb-inv num" inputmode="numeric" placeholder="購入額"><input class="nb-ret-in num" inputmode="numeric" placeholder="払戻"><input class="nb-memo-in" placeholder="メモ（任意：びわこ・大村など）"><button type="button" class="nb-go">記録</button></div>' +
        '<details><summary class="sub">全期間・月別を見る</summary>' + tiles(sa, "全期間の") + (mrows ? '<div class="tbl-wrap"><table><thead><tr><th>月</th><th class="r">件数</th><th class="r">購入</th><th class="r">払戻</th><th class="r">収支</th><th class="r">回収率</th></tr></thead><tbody>' + mrows + "</tbody></table></div>" : "") + "</details>" +
        '<p class="sub" style="margin:0">月の予算：<input class="nb-bud num" inputmode="numeric" value="' + (D.budget || "") + '" placeholder="例：10000" style="width:8em"> 円（決めておくと、超えたときに知らせます）</p></section>' +
        picker('fav', 'お気に入り選手', picks.fav, '<a class="sub" href="' + ROOT + 'racer/#fav">選手検索へ →</a>', '選手のページや検索で☆を押すと入ります。') +
        picker('motorFav', 'お気に入りモーター', picks.motorFav, '<a class="sub" href="' + ROOT + 'motor">モーター一覧へ →</a>', 'モーターの欄で☆を押すと入ります。通知は送りません。') +
        picker('racer', '選手メモ', picks.racer, '', '選手のページ、またはレースページから書けます。') +
        picker('motor', 'モーターメモ', picks.motor, '<a class="sub" href="' + ROOT + 'motor">モーター一覧へ →</a>', 'モーター一覧から書けます。') +
        '<section class="panel" style="display:grid;gap:8px"><h2>バックアップ</h2><p class="sub" style="margin:0">' + (Account.state().user ? '表示中のアカウントの記録をファイルに保存できます。読み込みでは異なる記録を勝手に上書きしません。' : '登録せずに使う記録は、この端末のブラウザに保存します。機種変更の前などにファイルへ保存してください。') + '</p><p class="sub nb-import-status" role="status"></p>' +
        '<div class="nb-add"><button type="button" class="nb-exp">ファイルに保存</button><label class="nb-imp-l">ファイルから読み込む<input type="file" class="nb-imp" accept="application/json,.json" hidden></label></div></section>';

      el.querySelectorAll('[data-note-pick]').forEach(function (select) {
        var kind = select.dataset.notePick, output = select.closest('.nb-picker').querySelector('.nb-picked');
        function show() {
          selected[kind] = select.value;
          var item = picks[kind].filter(function (x) { return x.key === select.value; })[0];
          if (!item) { output.innerHTML = ''; return; }
          output.innerHTML = '<p>' + (item.href ? '<a href="' + esc(item.href) + '">' + esc(item.name) + ' →</a>' : esc(item.name)) + '</p>' +
            (kind === 'racer' || kind === 'motor' ? memoBox(kind, item.key, 'メモ', kind === 'racer' ? {name:item.name} : item.extra) : '<button type="button" class="btn nb-unfav">★ お気に入りから外す</button>') +
            (kind === 'motor' || kind === 'motorFav' ? '<p class="sub">同じ号機でも入れ替わったら、登録内容を見直してください。</p>' : '');
          bindMemos(output);
          var remove = output.querySelector('.nb-unfav');
          if (remove) remove.addEventListener('click', function () { if (kind === 'fav') favSet(item.key, item.name, false); else motorFavSet(item.key, item.extra, false); draw(); });
        }
        select.addEventListener('change', show); show();
      });
      el.querySelector(".nb-go").addEventListener("click", function () {
        var inv = num(el.querySelector(".nb-inv").value);
        if (!inv) { el.querySelector(".nb-inv").focus(); return; }
        addBet({ date: (el.querySelector(".nb-date").value || "").replace(/-/g, "") || today(), memo: el.querySelector(".nb-memo-in").value.trim(), inv: inv, ret: num(el.querySelector(".nb-ret-in").value) });
        draw();
      });
      el.querySelector(".cal-prev").addEventListener("click", function () { curYm = shiftYm(curYm, -1); sel = ""; draw(); });
      el.querySelector(".cal-next").addEventListener("click", function () { curYm = shiftYm(curYm, 1); sel = ""; draw(); });
      el.querySelectorAll(".cal-d[data-day]").forEach(function (b) { b.addEventListener("click", function () { sel = sel === b.dataset.day ? "" : b.dataset.day; draw(); }); });
      var all = el.querySelector(".cal-all"); if (all) all.addEventListener("click", function () { sel = ""; draw(); });
      el.querySelector(".nb-bud").addEventListener("change", function (ev) { D.budget = num(ev.target.value); save(); draw(); });
      el.querySelector(".nb-exp").addEventListener("click", function () {
        var blob = new Blob([JSON.stringify(D, null, 1)], { type: "application/json" });
        var a = document.createElement("a"); a.href = URL.createObjectURL(blob); a.download = "teilog-note-" + today() + ".json";
        document.body.appendChild(a); a.click(); setTimeout(function () { URL.revokeObjectURL(a.href); a.remove(); }, 500);
      });
      el.querySelector(".nb-imp").addEventListener("change", function (ev) {
        var f = ev.target.files && ev.target.files[0]; if (!f) return;
        var startedEpoch = identityEpoch;
        f.text().then(function (t) {
          if (startedEpoch !== identityEpoch) throw new Error('ログイン状態が変わりました。もう一度ファイルを選んでください。');
          var x = JSON.parse(t);
          Account.importData(x); D = Account.data(); savedD = Model.copy(D); draw();
          el.querySelector('.nb-import-status').textContent = 'ファイルを読み込みました。';
        }).catch(function (error) { el.querySelector('.nb-import-status').textContent = error.message || '読み込めませんでした。元の記録は残っています。'; });
      });
      bindBetRows(el, draw);
    }
    draw();
  }

  function slots() {
    document.querySelectorAll(".nb-slot").forEach(function (el) {
      var ex = {};
      try { ex = JSON.parse(el.dataset.extra || "{}"); } catch (e) { }
      el.innerHTML = (el.dataset.kind === 'motor' ? '<button type="button" class="motor-fav-btn btn" data-mkey="' + esc(el.dataset.key) + '" data-extra="' + esc(JSON.stringify(ex)) + '"></button>' : '') + memoBox(el.dataset.kind, el.dataset.key, el.dataset.label || "", ex);
      bindMemos(el);
    });
  }
  function motorMarks() {
    document.querySelectorAll(".nb-mark-m").forEach(function (el) {
      var motor = D.motor[el.dataset.mkey] || {};
      el.innerHTML = (motor.favorite ? '<span class="fav-mark" title="お気に入りモーター">★</span>' : '') + (motor.text ? '<span class="pill nb-mark">メモ</span>' : '');
    });
  }

  // ---- お気に入り選手
  var favCbs = [];
  function motorFavSet(key, extra, on) {
    var row = D.motor[key] || {};
    if (on) D.motor[key] = Object.assign({}, row, extra, {favorite:true,t:row.t || today()});
    else { delete row.favorite; if (!row.text) delete D.motor[key]; }
    save(); favBtns(); motorMarks();
  }
  function favN() { return Object.keys(D.fav).length; }
  function favSet(t, name, on) {
    if (!t) return;
    if (on) D.fav[t] = { name: name || (D.fav[t] || {}).name || t, t: today() }; else delete D.fav[t];
    save(); favBtns(); marks(); favCbs.forEach(function (f) { try { f(); } catch (e) { } });
    var ft = document.getElementById("fav-today"); if (ft) favToday(ft);
  }
  // ログアウトのままお気に入りを付けた直後に、ボタンの近くへ1行だけログインの案内を出す
  // その訪問（タブのセッション）で最初の1回だけ。ログイン中・ログイン状態の確認中は出さない
  function loginHint(btn, kind) {
    var A = window.TeiNoteAccount, st = A && A.state();
    if (!st || !st.configured || st.user || !st.ready || st.mode === 'loading') return;
    try { if (sessionStorage.getItem('teilog-fav-hint')) return; sessionStorage.setItem('teilog-fav-hint', '1'); } catch (e) { }
    var text = kind === 'motor' ? 'ログインすると、お気に入りが端末間で共有できます'
      : 'ログインすると、お気に入りが端末間で共有できて、この選手が出る朝に通知が届きます';
    var html = '<span>' + esc(text) + '</span>\u3000<a href="' + ROOT + 'mynote#note-account">ログイン →</a>';
    var row = btn.closest('tr');
    if (row) {
      var tr = document.createElement('tr'); tr.className = 'fav-hint-row';
      var td = document.createElement('td'); td.colSpan = row.children.length || 1; td.innerHTML = '<p class="fav-hint" role="status">' + html + '</p>';
      tr.appendChild(td); row.after(tr); return;
    }
    var p = document.createElement('p'); p.className = 'fav-hint'; p.setAttribute('role', 'status'); p.innerHTML = html;
    (btn.closest('h1,h2,h3') || btn).after(p);
  }
  function favBtns(root) {
    (root || document).querySelectorAll('.motor-fav-btn').forEach(function (b) {
      var on = !!(D.motor[b.dataset.mkey] || {}).favorite;
      b.textContent = on ? '★ お気に入り' : '☆ お気に入り'; b.classList.toggle('on', on); b.setAttribute('aria-pressed', String(on));
      if (!b.dataset.bound) { b.dataset.bound = 1; b.addEventListener('click', function (ev) { ev.preventDefault(); ev.stopPropagation(); var ex = {}; try { ex = JSON.parse(b.dataset.extra || '{}'); } catch (_) {} var on = !(D.motor[b.dataset.mkey] || {}).favorite; motorFavSet(b.dataset.mkey, ex, on); if (on) loginHint(b, 'motor'); }); }
    });
    (root || document).querySelectorAll(".fav-btn").forEach(function (b) {
      var on = !!D.fav[b.dataset.toban];
      b.hidden = false; b.textContent = on ? "★" : "☆"; b.classList.toggle("on", on);
      b.setAttribute("aria-pressed", on ? "true" : "false");
      b.title = on ? "お気に入りから外す" : "お気に入りに入れる";
      if (!b.dataset.bound) {
        b.dataset.bound = 1;
        b.addEventListener("click", function (ev) { ev.preventDefault(); ev.stopPropagation(); var on = !D.fav[b.dataset.toban]; favSet(b.dataset.toban, b.dataset.name, on); if (on) loginHint(b, 'racer'); });
      }
    });
  }
  var todayP = null;
  function loadToday() {
    if (!todayP) todayP = fetch(ROOT + "fav-today.json", { cache: "no-cache" }).then(function (r) { return r.ok ? r.json() : {}; }).catch(function () { return {}; });
    return todayP;
  }
  function past(dl) {
    if (!dl) return false;
    var n = new Date(Date.now() + (new Date().getTimezoneOffset() + 540) * 60000), hm = ("0" + n.getHours()).slice(-2) + ":" + ("0" + n.getMinutes()).slice(-2);
    return hm >= dl;
  }
  function raceChips(xs) {
    return (xs || []).map(function (x) {
      return '<a class="chip ' + (past(x[3]) ? "gc" : "tg") + '" href="' + ROOT + x[2].replace(/\.html$/, '') + '"><span class="bt b' + x[4] + '">' + x[4] + "</span>" + esc(x[0]) + " " + x[1] + "R" + (x[3] ? ' <small class="num">' + esc(x[3]) + "</small>" : "") + "</a>";
    }).join("");
  }
  function favToday(el) {
    if (!favN()) { el.hidden = true; return; }
    loadToday().then(function (d) {
      var R = (d && d.racers) || {}, on = [];
      Object.keys(D.fav).forEach(function (t) { if (R[t]) on.push(t); });
      on.sort(function (a, b) { return (R[a][0][3] || "").localeCompare(R[b][0][3] || ""); });
      el.innerHTML = '<h2>今日出走するお気に入り <small>' + on.length + "人／☆" + favN() + '人・<a href="' + ROOT + 'racer/#fav">一覧</a></small></h2>' +
        (on.length ? '<ul class="fav-ul">' + on.map(function (t) { return '<li><a href="' + ROOT + "racer/" + esc(t) + '"><b>★ ' + esc(tight(D.fav[t].name)) + "</b></a> " + raceChips(R[t]) + "</li>"; }).join("") + "</ul>"
          : '<p class="sub" style="margin:0">今日はお気に入りの選手の出走はありません。</p>');
      el.hidden = false;
    });
  }
  window.TeiFav = {
    all: function () { return D.fav; }, has: function (t) { return !!D.fav[t]; }, set: favSet, bind: favBtns,
    today: loadToday, chips: raceChips, onChange: function (f) { favCbs.push(f); }
  };

  function init() {
    slots(); motorMarks(); favBtns();
    document.querySelectorAll("#fav-today").forEach(favToday);
    document.addEventListener("input", debounce(motorMarks, 500));
    document.querySelectorAll("#mynote[data-rno]").forEach(racePanel);
    document.querySelectorAll("#racer-memo").forEach(racerPanel);
    document.querySelectorAll("#note-app").forEach(notePage);
    marks();
    lockFields();
  }
  function lockFields() {
    var busy = !Account.state().ready;
    document.querySelectorAll('#note-app input, #note-app select, #note-app textarea, #note-app button, #mynote textarea, #racer-memo textarea, .nb-slot textarea, .fav-btn, .motor-fav-btn').forEach(function (el) { el.disabled = busy; });
  }
  function refresh(reason) {
    if (reason === 'status' || reason === 'saved') { lockFields(); return; }
    if (reason === 'identity') identityEpoch++;
    var active = document.activeElement;
    if (reason !== 'identity' && active && active.matches('#note-app input, #note-app select, #note-app textarea, #mynote textarea, #racer-memo textarea, .nb-slot textarea')) {
      active.addEventListener('blur', function () { refresh('data'); }, {once:true}); return;
    }
    D = Account.data(); savedD = Model.copy(D);
    slots(); motorMarks(); favBtns();
    document.querySelectorAll('#mynote[data-rno]').forEach(racePanel);
    document.querySelectorAll('#racer-memo').forEach(racerPanel);
    document.querySelectorAll('#note-app').forEach(notePage);
    document.querySelectorAll('#fav-today').forEach(favToday);
    marks(); favCbs.forEach(function (f) { try { f(); } catch (_) {} }); lockFields();
  }
  Account.subscribe(refresh);
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init); else init();
})();
