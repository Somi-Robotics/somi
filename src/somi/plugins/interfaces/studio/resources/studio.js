"use strict";
const $ = (id) => document.getElementById(id),
    body = document.body;
const node = (tag, text = "", cls = "") => {
    const n = document.createElement(tag);
    n.textContent = text;
    n.className = cls;
    return n;
};
function button(label, fn, cls = "") {
    const b = node("button", label, cls);
    b.type = "button";
    b.onclick = fn;
    return b;
}
const tab = crypto.randomUUID();
let auth = location.hash.slice(1);
try {
    auth ||= sessionStorage.getItem("studio-key");
} catch {}
history.replaceState(null, "", location.pathname);
window.addEventListener("hashchange", () => {
    if (location.hash) location.reload();
});
function reconnect(reason) {
    $("reason").textContent = reason;
    $("access").hidden = false;
    for (const el of document.querySelectorAll("header,main,footer"))
        el.inert = true;
    $("privateLink").focus();
}
$("pair").onsubmit = (event) => {
    event.preventDefault();
    const value = $("privateLink").value.trim();
    $("privateLink").value = "";
    let url;
    try {
        url = new URL(value);
    } catch {}
    if (
        !url ||
        url.origin !== location.origin ||
        url.pathname !== "/" ||
        !/^#[a-zA-Z0-9_-]{43}$/.test(url.hash)
    ) {
        $("reason").textContent =
            "请使用当前地址 " +
            location.origin +
            " 对应的完整链接。若端口变了，请在地址栏打开新链接。";
        return;
    }
    location.replace(url.hash);
};
let meta,
    state,
    online = false,
    pending = false,
    events = false,
    lastMessages = "",
    lastEvents = "",
    lastSeen = 0;
const input = $("form").querySelector("textarea");
async function api(path, data = {}) {
    const r = await fetch("/" + path, {
        method: "POST",
        headers: {
            Authorization: "Bearer " + auth,
            "Content-Type": "application/json",
            "X-Studio-Tab": tab,
        },
        body: JSON.stringify(data),
        signal: AbortSignal.timeout(4500),
    });
    if (r.status === 403) {
        try {
            sessionStorage.removeItem("studio-key");
        } catch {}
        reconnect("访问凭据失效或请求被拒绝。服务重启后需要重新连接。");
        throw Error("请重新连接");
    }
    if (!r.ok) throw Error((await r.json()).error || "连接失败");
    return path === "frame" ? r : r.json();
}
const sources = new Map(),
    clips = new Map();
let selected = "overview",
    panels = [];
const hero = $("hero");
let view = null,
    drag = null;
function resetOrbit() {
    view = null;
    video();
}
$("homeView").onclick = () => {
    selected = "overview";
    build();
    resetOrbit();
};
hero.ondblclick = resetOrbit;
hero.oncontextmenu = (e) => e.preventDefault();
hero.ondragstart = (e) => e.preventDefault();
function pose() {
    return view || [90, -35.6, 1.66, 0, 0.0, -0.016];
}
hero.onpointerdown = (e) => {
    if (selected !== "overview" || !online) return;
    hero.setPointerCapture(e.pointerId);
    drag = { x: e.clientX, y: e.clientY, pan: e.button !== 0 || e.shiftKey };
};
hero.onlostpointercapture = () => (drag = null);
hero.onpointermove = (e) => {
    if (!drag || selected !== "overview") return;
    const dx = e.clientX - drag.x,
        dy = e.clientY - drag.y;
    drag.x = e.clientX;
    drag.y = e.clientY;
    let [a, b, d, x, y, z] = pose();
    if (drag.pan) {
        const r = (a * Math.PI) / 180,
            t = (b * Math.PI) / 180,
            k = d / hero.clientHeight;
        x += k * (-dx * Math.sin(r) - dy * Math.sin(t) * Math.cos(r));
        y += k * (dx * Math.cos(r) - dy * Math.sin(t) * Math.sin(r));
        z += k * dy * Math.cos(t);
    } else {
        a = (a - dx * 0.4) % 360;
        b = clamp(b - dy * 0.35, -89, 89);
    }
    view = [a, b, d, ...[x, y, z].map((v) => clamp(v, -3, 3))];
};
hero.onwheel = (e) => {
    if (selected !== "overview") return;
    e.preventDefault();
    view = [...pose()];
    view[2] = clamp(view[2] * Math.exp(Math.sign(e.deltaY) * 0.12), 0.1, 8);
};
const trends = new Map(),
    modes = {},
    colors = ["#81e2c3", "#f6b76d", "#7cbaff", "#f599bf", "#c5adff", "#dbdf73"];
function sample() {
    for (const [key, s] of sources) {
        if (s.camera) continue;
        const raw = state.robots[s.id][s.field];
        if (raw == null) { trends.delete(key); continue; }
        const values = [raw].flat().map((x) => x * s.scale);
        const points = trends.get(key) || [];
        if (points.at(-1)?.tick !== state.tick) {
            points.push({ tick: state.tick, t: state.sim_time, v: values });
            if (points.length > 180) points.shift();
            trends.set(key, points);
        }
    }
}
function chart(m, s, points) {
    let c = m.querySelector("canvas");
    if (!c) {
        c = node("canvas");
        m.replaceChildren(c, node("div", "", "legend"));
    }
    const w = (c.width = Math.max(c.clientWidth, 1) * 2),
        h = (c.height = Math.max(c.clientHeight, 1) * 2);
    const ctx = c.getContext("2d"),
        all = points.flatMap((p) => p.v),
        lo = Math.min(...all),
        hi = Math.max(...all),
        span = hi - lo || 1;
    const last = points.at(-1),
        dt = last.t - points[0].t;
    ctx.lineWidth = 2;
    ctx.strokeStyle = "#283438";
    for (let i = 1; i < 4; i++) {
        ctx.beginPath();
        ctx.moveTo(0, (h * i) / 4);
        ctx.lineTo(w, (h * i) / 4);
        ctx.stroke();
    }
    const legend = m.lastChild;
    legend.replaceChildren();
    last.v.forEach((v, i) => {
        const color = colors[i % colors.length];
        ctx.strokeStyle = ctx.fillStyle = color;
        ctx.lineWidth = 3;
        ctx.beginPath();
        let x, y;
        for (const p of points) {
            x = 5 + ((w - 10) * (p.t - points[0].t)) / (dt || 1);
            y = h / 2 - ((p.v[i] - (hi + lo) / 2) * (h - 14)) / span;
            ctx.lineTo(x, y);
        }
        ctx.stroke();
        ctx.beginPath();
        ctx.arc(x, y, 4, 0, Math.PI * 2);
        ctx.fill();
        const label = node(
            "span",
            (s.axes?.[i] || (last.v.length > 1 ? "J" + (i + 1) : "")) +
                " " +
                v.toFixed(1),
        );
        label.style.color = color;
        legend.append(label);
    });
    legend.append(
        node("span", s.unit + " · " + (dt ? dt.toFixed(2) + " s" : "等待运动")),
    );
    c.title =
        "仿真时间 " +
        points[0].t.toFixed(2) +
        " – " +
        last.t.toFixed(2) +
        " s · " +
        lo.toFixed(2) +
        " – " +
        hi.toFixed(2) +
        " " +
        s.unit;
}
const expandedRobots = new Set();
$("custom").parentElement.addEventListener("toggle", (event) => {
    if (event.target.open) return;
    expandedRobots.clear();
    for (const group of $("custom").querySelectorAll("details"))
        group.open = false;
    const search = $("custom").querySelector("input");
    if (search?.value) {
        search.value = "";
        search.dispatchEvent(new Event("input"));
    }
    $("custom").scrollTop = 0;
});
function choose() {
    const custom = $("custom");
    const search = node("input");
    search.placeholder = "搜索机器人、传感器或单位";
    search.type = "search";
    search.value = custom.querySelector("input")?.value || "";
    const grid = node("div", "", "catalog");
    custom.replaceChildren(search, grid);
    function fill() {
        grid.replaceChildren();
        for (const id of Object.keys(state.robots)) {
            const matches = [...sources].filter(
                ([key, s]) =>
                    s.id === id &&
                    (key + " " + s.name + " " + (s.unit || ""))
                        .toLowerCase()
                        .includes(search.value.toLowerCase()),
            );
            if (!matches.length) continue;
            const group = node("details");
            const title = node("summary", id);
            const count = panels.filter(
                (k) => sources.get(k)?.id === id,
            ).length;
            title.append(node("span", "已选 " + count));
            group.open = expandedRobots.has(id);
            group.ontoggle = () => {
                if (!group.isConnected) return;
                if (group.open) expandedRobots.add(id);
                else expandedRobots.delete(id);
            };
            group.append(title);
            grid.append(group);
            for (const [key, s] of matches) {
                const row = node("div", "", "signal"),
                    i = panels.indexOf(key);
                row.append(node("span", s.name.split(" · ").at(-1)));
                const add = (mode) => {
                    if (i < 0) panels.push(key);
                    modes[key] = mode;
                    build();
                };
                for (const [mode, label] of s.camera
                    ? [["image", "画面"]]
                    : [
                          ["number", "数值"],
                          ["chart", "曲线"],
                      ]) {
                    const on =
                        i >= 0 &&
                        (modes[key] === mode ||
                            (!modes[key] && mode !== "chart"));
                    row.append(button(label, () => add(mode), on ? "on" : ""));
                }
                if (i >= 0) {
                    for (const dir of [-1, 1]) {
                        const b = button(dir < 0 ? "↑" : "↓", () => {
                            [panels[i], panels[i + dir]] = [
                                panels[i + dir],
                                key,
                            ];
                            build();
                        });
                        b.disabled = !panels[i + dir];
                        b.title = dir < 0 ? "前移" : "后移";
                        row.append(b);
                    }
                    row.append(
                        button("移除", () => {
                            panels.splice(i, 1);
                            if (selected === key) selected = "overview";
                            build();
                        }),
                    );
                }
                group.append(row);
            }
        }
        if (!grid.childElementCount) grid.append(node("p", "没有匹配的数据源"));
    }
    search.oninput = fill;
    fill();
}

function initSources() {
    const names = {
        overview: "全景",
    };
    for (const key of meta.cameras)
        sources.set(key, {
            name: key
                .split("__")
                .map((x) => names[x] || x)
                .join(" · "),
            camera: true,
            id: meta.camera_owners[key]?.[0] || "环境",
        });
    for (const id of Object.keys(state.robots)) {
        for (const sig of meta.displays[id]) {
            sources.set(id + ":" + sig.field, {
                ...sig,
                id,
                name: (names[id] || id) + " · " + sig.label,
            });
        }
    }
    sample();
    const defaults = Object.entries(meta.camera_owners)
        .filter(([, [id,name]]) => state.robots[id].cameras.includes(name))
        .map(([key])=>key).slice(0,2);
    if (!meta.cameras.length) defaults.push(...Array.from(sources.keys()).slice(0,2));
    selected = meta.commands.includes("/survey") && defaults.length ? defaults[0] : "overview";
    panels = defaults.slice();
    try {
        const saved = JSON.parse(localStorage.getItem("views-" + meta.scene));
        if (saved) {
            Object.assign(modes, saved.modes);
            panels = saved.panels.filter(
                (k) => sources.has(k) && k !== "overview",
            );
            if (sources.has(saved.selected)) selected = saved.selected;
        }
    } catch {}
    $("resetViews").onclick = () => {
        panels = defaults.slice();
        selected = "overview";
        build();
    };
    build();
}
function build() {
    if (!sources.has(selected)) selected = panels[0] || sources.keys().next().value;
    localStorage.setItem(
        "views-" + meta.scene,
        JSON.stringify({ panels, selected, modes }),
    );
    $("current").textContent = sources.get(selected)?.name || "无数据源";
    $("total").textContent = panels.length;
    for (const id of ["hero", "sources", "panels"]) $(id).replaceChildren();
    function show(k) {
        selected = k;
        build();
    }
    function panel(host, k) {
        const s = sources.get(k);
        const value = node(
            s.camera ? "img" : "div",
            "",
            s.camera ? "" : "meter",
        );
        value.dataset.key = k;
        if (s.camera) {
            value.alt = s.name;
            if (clips.get(k)?.url) value.src = clips.get(k).url;
        }
        host.append(value, node("span", s.name, "caption"));
    }
    if (selected) panel(hero, selected);
    else hero.append(node("p","设备未提供图像或数值信号，可通过 /state 查看状态。"));
    hero.classList.toggle("orbit", selected === "overview");
    hero.title =
        selected === "overview"
            ? "拖动旋转 · 右键或 Shift 拖动平移 · 滚轮缩放 · 双击复位"
            : "";
    if (selected === "overview")
        hero.querySelector(".caption").textContent =
            "拖动旋转 · 右键平移 · 滚轮缩放";
    for (const key of ["overview", ...panels].filter(k => sources.has(k))) {
        const s = sources.get(key);
        $("sources").append(
            button(s.name, () => show(key), key === selected ? "on" : ""),
        );
        if (key !== "overview") {
            const card = button(
                "",
                () => show(key),
                key === selected ? "on" : "",
            );
            panel(card, key);
            $("panels").append(card);
        }
    }
    if (!panels.length)
        $("panels").append(
            button(
                "＋ 添加传感器或状态",
                () => ($("custom").parentElement.open = true),
            ),
        );
    const scroll = $("custom").scrollTop;
    choose();
    $("custom").scrollTop = scroll;
    updateMeters();
}
function updateMeters() {
    document.querySelectorAll(".meter").forEach((m) => {
        const key = m.dataset.key,
            s = sources.get(key),
            points = trends.get(key);
        if (!points) { m.textContent="暂无数据"; return; }
        if (modes[key] === "chart") {
            m.classList.add("plot");
            chart(m, s, points);
            return;
        }
        const v = points.at(-1).v;
        m.textContent =
            v
                .map(
                    (x, i) =>
                        (s.axes?.[i] || (v.length > 1 ? "J" + (i + 1) : "")) +
                        " " +
                        x.toFixed(1),
                )
                .join("   ") +
            " " +
            s.unit;
    });
}
let liveState,
    replay = null,
    seeking = false,
    requested,
    playing = false,
    speed = 1;
let playbackId = 0;
const slider = $("scrub");
function showSnapshot() {
    state = replay ? { ...liveState, ...replay } : liveState;
    const { first, last, stride } = liveState.timeline;
    if (replay && replay.tick < first && !seeking) {
        stopPlayback();
        $("note").textContent = "之前的回放已过期，已定位到最早可用帧";
        seek(first);
    }
    slider.min = first;
    slider.max = last;
    slider.step = stride;
    slider.disabled = first === last;
    slider.value = replay?.tick ?? last;
    slider.style.setProperty(
        "--seen",
        (100 * (slider.value - first)) / Math.max(last - first, 1) + "%",
    );
    $("clock").textContent = state.sim_time.toFixed(2) + " s";
    $("transport").hidden = !replay;
    $("status").textContent = replay
        ? "回放 · 只读　|　" +
          (liveState.busy ? "实时任务仍在执行" : "实时任务空闲")
        : state.renderer_error
          ? "渲染失败，请检查 OpenGL"
          : (meta.cameras.length ? "仿真" : "遥测") + "　·　" + state.tick + " ticks　·　" + meta.tools + " tools";
    sample();
    updateMeters();
    info();
    controls();
}
function stopPlayback() {
    playbackId++;
    playing = false;
    $("play").textContent = "▶";
}
async function seek(at) {
    requested = at;
    if (seeking) return;
    seeking = true;
    controls();
    try {
        while (requested !== undefined) {
            const tick = requested;
            requested = undefined;
            const {revision, ...data} = await api("seek", { at: tick });
            liveState.revision = Math.max(liveState.revision, revision);
            if (!replay || tick === null || tick < replay.tick) trends.clear();
            replay = tick === null ? null : data;
            showSnapshot();
            video();
        }
    } catch (e) {
        stopPlayback();
        $("note").textContent = "回放已过期或连接异常，请回到实时";
        $("transport").hidden = false;
    } finally {
        seeking = false;
        controls();
    }
}
slider.oninput = () => {
    stopPlayback();
    seek(Number(slider.value));
};
$("live").onclick = () => {
    stopPlayback();
    seek(null);
};
function step(direction) {
    const { first, last, stride } = liveState.timeline;
    return seek(
        Math.min(last, Math.max(first, replay.tick + direction * stride)),
    );
}
$("prev").onclick = () => {
    stopPlayback();
    if (replay) step(-1);
};
$("next").onclick = () => {
    stopPlayback();
    if (replay) step(1);
};
$("rate").onclick = () => {
    speed = speed === 2 ? 0.5 : speed * 2;
    $("rate").textContent = speed + "×";
};
$("play").onclick = () => {
    if (playing || !replay) return stopPlayback();
    playing = true;
    $("play").textContent = "Ⅱ";
    const playback = ++playbackId;
    let previous = performance.now(),
        position = replay.tick;
    function advance() {
        if (!playing || !replay || playback !== playbackId) return;
        const { first, last, stride, dt } = liveState.timeline;
        if (replay.tick >= last) return stopPlayback();
        const now = performance.now();
        position += ((now - previous) * speed) / (1000 * dt);
        previous = now;
        if (!seeking && (!sources.get(selected)?.camera || clips.get(selected)?.tick === replay.tick)) {
            const tick = Math.min(
                last,
                Math.max(first, stride * Math.floor(position / stride)),
            );
            if (tick > replay.tick) seek(tick);
        }
        requestAnimationFrame(advance);
    }
    advance();
};
async function video() {
    if (online && !document.hidden) {
        const keys = new Set([selected, ...panels]);
        for (const k of keys) {
            if (!sources.get(k)?.camera) continue;
            const clip = clips.get(k) || {};
            const angle = clip.waiting ?? (k === "overview" ? view : null);
            if (
                clip.pending ||
                (clip.tick === state.tick && clip.view === angle)
            )
                continue;
            clips.set(k, clip);
            clip.pending = true;
            const at = replay?.tick ?? null;
            api("frame", {
                at,
                name: k,
                view: angle,
                tick: clip.view === angle ? clip.tick : null,
            })
                .then(async (r) => {
                    if (at !== (replay?.tick ?? null)) return;
                    if (r.status === 204) {
                        clip.waiting = angle;
                        return;
                    }
                    clip.waiting = null;
                    const blob = await r.blob();
                    if (at !== (replay?.tick ?? null)) return;
                    const url = URL.createObjectURL(blob);
                    const old = clip.url;
                    clip.tick = Number(r.headers.get("X-Somi-Tick"));
                    clip.view = angle;
                    clip.url = url;
                    for (const img of document.images)
                        if (img.dataset.key === k) img.src = url;
                    if (old) URL.revokeObjectURL(old);
                })
                .catch(() => {
                    clip.tick = null;
                })
                .finally(() => {
                    clip.pending = false;
                });
        }
    }
}
let sessions = [],
    active;
function session(id = crypto.randomUUID(), name = "新会话") {
    return { id, name, draft: "" };
}
function list() {
    const q = $("query").value.toLowerCase();
    $("history").replaceChildren(
        ...sessions
            .filter((s) => s.name.toLowerCase().includes(q))
            .map((s) =>
                button(s.name, () => select(s), s === active ? "on" : ""),
            ),
    );
}
function select(s) {
    if (active) active.draft = input.value;
    active = s;
    input.value = s.draft;
    $("edit").hidden = $("menu").hidden = true;
    $("name").textContent = s.name;
    lastMessages = "";
    list();
    messages();
}
function formatted(text) {
    const out = node("div", "", "answer");
    function inline(el, str) {
        for (const part of str.split(/(\*\*[^*]+\*\*|`[^`]+`)/g)) {
            if (part.startsWith("**") && part.endsWith("**") && part.length > 4)
                el.append(node("strong", part.slice(2, -2)));
            else if (
                part.startsWith("`") &&
                part.endsWith("`") &&
                part.length > 2
            )
                el.append(node("code", part.slice(1, -1)));
            else el.append(part);
        }
    }
    let pre, list;
    for (const line of text.split(/\r?\n/)) {
        if (line.trim().startsWith("```")) {
            if (pre) pre = null;
            else {
                pre = node("pre");
                out.append(pre);
            }
            list = null;
            continue;
        }
        if (pre) {
            pre.append(line + "\n");
            continue;
        }
        const item = line.match(/^\s*([-*+]\s+|\d+[.)]\s+)(.+)/);
        if (item) {
            const type = /^\d/.test(item[1]) ? "ol" : "ul";
            if (list?.localName !== type) {
                list = node(type);
                if (type === "ol") list.start = parseInt(item[1]);
                out.append(list);
            }
            const li = node("li");
            inline(li, item[2]);
            list.append(li);
            continue;
        }
        list = null;
        if (!line.trim()) continue;
        const heading = line.match(/^#{1,6}\s+(.+)/);
        const block = node(heading ? "h3" : "p");
        inline(block, heading ? heading[1] : line);
        out.append(block);
    }
    return out;
}
function libraryTab(work) {
    for (const tab of [$("chatsTab"), $("workTab")]) {
        const active = (tab.id === "workTab") === work;
        tab.classList.toggle("on", active);
        tab.setAttribute("aria-selected", String(active));
        tab.tabIndex = active ? 0 : -1;
        $(tab.getAttribute("aria-controls")).hidden = !active;
    }
}
$("chatsTab").onclick = () => libraryTab(false);
$("workTab").onclick = () => libraryTab(true);
$("libraryTabs").onkeydown = (e) => {
    if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(e.key)) return;
    e.preventDefault();
    const work =
        e.key === "End" || (e.key !== "Home" && e.target.id === "chatsTab");
    libraryTab(work);
    $(work ? "workTab" : "chatsTab").focus();
};
function inspect(title, rows = []) {
    body.classList.remove("hideL");
    libraryTab(true);
    const area = $("inspector");
    area.hidden = false;
    const head = node("div", "", "bar"),
        content = node("div", "", "detailScroll");
    head.append(
        node("b", title),
        node("span", "", "fill"),
        button("返回", () => {
            area.hidden = true;
        }),
    );
    area.replaceChildren(head, content);

    for (const [name, value] of rows) {
        const section = node("div", "", "fact");
        section.append(node("h4", name), node("p", value || "—"));
        content.append(section);
    }
    return content;
}
function foldGroup(title, count, expanded = false) {
    const group = node("details", "", "collection");
    group.open = expanded;
    const label = node("summary", title);
    label.append(node("span", String(count), "quantity"));
    group.append(label);
    return group;
}
function catalog(content, items) {
    const groups = new Map();
    for (const item of items) {
        if (!groups.has(item.group)) groups.set(item.group, []);
        groups.get(item.group).push(item);
    }
    const states = {
        candidate: "候选",
        hypothesis: "假设",
        draft: "草稿",
        reviewed: "已审核",
        verified: "已验证",
    };
    for (const [title, list] of groups) {
        const section = foldGroup(title, list.length, groups.size === 1);
        for (const item of list) {
            const card = node("details", "", "record");
            const label = node("summary");
            label.append(node("b", item.title));
            if (item.status)
                label.append(
                    node(
                        "span",
                        item.approved
                            ? states[item.status] || item.status
                            : "待审核",
                        item.approved ? "pill held" : "pill warn",
                    ),
                );
            card.append(label);
            if (item.detail) card.append(node("p", item.detail, "evidence"));
            for (const line of item.lines)
                card.append(node("p", line, "lesson"));
            if (item.ref) card.append(node("p", item.ref, "evidence"));
            section.append(card);
        }
        content.append(section);
    }
}
const pages = {
    experience: "经验库",
    pending: "待审核",
    caches: "轨迹缓存",
    guard: "安全约束",
};
async function libraryPage(page) {
    const content = inspect(pages[page]);
    const controls = node("div", "", "filterLine"),
        filter = node("input"),
        list = node("div");
    filter.type = "search";
    filter.placeholder = "搜索机器人、主题或内容";
    controls.append(
        filter,
        button("刷新", () => libraryPage(page)),
    );
    content.before(controls);
    content.append(node("p", "读取工作空间…"));
    try {
        const data = await api("library", { section: page });
        if (!content.isConnected) return;
        content.replaceChildren(list);
        function render() {
            const q = filter.value.trim().toLowerCase();
            list.replaceChildren();
            for (const [id, items] of Object.entries(data)) {
                if (!items) {
                    list.append(
                        node("p", id + " · 读取失败，请检查工作空间文件"),
                    );
                    continue;
                }
                const matches = items.filter((item) =>
                    [id, item.title, item.ref, item.group, ...item.lines]
                        .join(" ")
                        .toLowerCase()
                        .includes(q),
                );
                if (q && !matches.length) continue;
                const robot = foldGroup(id, matches.length, !!matches.length);
                if (!matches.length)
                    robot.append(node("p", "暂无记录", "evidence"));
                catalog(robot, matches);
                list.append(robot);
            }
            if (!list.childElementCount)
                list.append(node("p", "没有匹配的记录"));
            else if (Object.values(data).every((items) => items?.length === 0))
                list.prepend(
                    node(
                        "p",
                        "当前场景暂无" + pages[page] + "记录。",
                        "evidence",
                    ),
                );
        }
        filter.oninput = render;
        render();
    } catch {
        content.replaceChildren(node("p", "无法读取，请检查连接后刷新。"));
    }
}
function management() {
    for (const b of document.querySelectorAll("#memoryNav button[data-page]"))
        b.onclick = () => libraryPage(b.dataset.page);
    const workspace = () => {
        const content = inspect("当前工作空间", [
            ["空间", meta.workspace],
            ["场景", meta.scene],
        ]);
        content.append(node("h4", "机器人与工具"));
        catalog(
            content,
            meta.capabilities.map((t) => {
                const [group, title] = t.name.split("__");
                return {
                    group,
                    title: title || group,
                    lines: [t.summary],
                    detail: t.params.length
                        ? "参数 · " + t.params.join(", ")
                        : "无需参数",
                };
            }),
        );
    };
    $("brand").onclick = $("path").onclick = $("workspace").onclick = workspace;
    $("system").onclick = () =>
        inspect("系统快照", [
            ["仿真时间", state.sim_time.toFixed(3) + " s"],
            ["控制权", $("connection").textContent],
            ["运行模式", $("mode").textContent],
            ["模型", meta.model || "未启用"],
            ["渲染", state.renderer_error ? "异常" : (meta.cameras.length ? "可用" : "无画面")],
            ["相机", meta.cameras.join("\n")],
            ["事件丢弃数", String(state.dropped)],
        ]);
    $("pluginCount").textContent = meta.plugins.length;
    $("plugins").onclick = () => {
        const kinds = {
            driver: "驱动",
            capability: "能力",
            scene: "场景",
            service: "服务",
            interface: "交互",
            bundle: "插件包",
        };
        catalog(
            inspect("插件目录"),
            meta.plugins.map((p) => ({
                group: kinds[p.kind] || p.kind,
                title: p.name || p.id,
                detail: p.id + " · v" + p.version,
                lines: [
                    p.summary || "暂无说明",
                    "来源 · " + p.source,
                    "依赖 · " + (p.requires.join(", ") || "无"),
                    "缺失依赖 · " + (p.missing.join(", ") || "无"),
                    ...(p.dependencies || []),
                ],
            })),
        );
    };
}

function updatePartial() {
    const target = $("partial");
    if (!target || target.dataset.last === state.partial) return;
    const box = $("messages"),
        follow = box.scrollHeight - box.scrollTop - box.clientHeight < 60;
    target.dataset.last = state.partial;
    if (state.partial)
        target.replaceChildren(node("h4", "✦　Somi"), formatted(state.partial));
    else target.replaceChildren(node("p", "Somi 正在思考…", "thinking"));
    if (follow) box.scrollTop = box.scrollHeight;
}
function messages() {
    if (!active || !state) return;
    const entries = state.messages.filter((m) => m.channel === active.id),
        key = JSON.stringify([entries, state.active_run, online]);
    if (lastMessages === key) {
        updatePartial();
        return;
    }
    lastMessages = key;
    const box = $("messages");
    box.replaceChildren();
    if (!entries.length) {
        box.append(
            node("h4", "✦　Somi"),
            node(
                "p",
                meta.model
                    ? "输入任务可调用模型并驱动仿真。每次发送独立执行。"
                    : "本地控制已就绪。可查询设备状态，输入 / 查看可用指令。",
            ),
        );
        if (meta.commands.length) {
            for (const cmd of meta.commands) {
                const label=commandLabel(cmd);
                box.append(
                    button(label, () => {
                        input.value = cmd;
                        send();
                    }),
                );
            }
        }
        box.append(
            button("查看机器人状态", () => {
                input.value = "/state";
                send();
            }),
        );
    }
    let steps;
    for (const m of entries) {
        if (m.role === "tool") {
            if (!steps) {
                steps = node("details", "", "steps");
                steps.append(node("summary", "执行记录"));
                box.append(steps);
            }
            steps.append(node("p", m.text, "tool"));
            continue;
        }
        steps = null;
        if (m.role === "reply")
            box.append(node("h4", "✦　Somi"), formatted(m.text));
        else
            box.append(
                node("p", m.text, m.role === "user" ? "bubble" : m.role),
            );
    }
    if (
        online &&
        state.active_run &&
        entries.some((m) => m.run === state.active_run)
    ) {
        const q = entries.find(
            (m) => m.run === state.active_run && m.role === "user",
        );
        if (q?.text.startsWith("/"))
            box.append(node("p", "正在执行指令…", "thinking"));
        else if (
            !entries.some(
                (m) => m.run === state.active_run && m.role === "reply",
            )
        ) {
            const partial = node("div");
            partial.id = "partial";
            box.append(partial);
            updatePartial();
        }
    }
    box.scrollTop = box.scrollHeight;
}
$("new").onclick = () => {
    body.classList.remove("hideL", "zoom");
    libraryTab(false);
    sessions.unshift(session());
    $("query").value = "";
    select(sessions[0]);
    input.focus();
};
$("query").oninput = list;
$("rename").onclick = () => {
    $("edit").hidden = false;
    $("edit").elements[0].value = active.name;
    $("edit").elements[0].select();
};
$("edit").onsubmit = (e) => {
    e.preventDefault();
    active.name = e.target.elements[0].value.trim() || active.name;
    select(active);
};
$("copy").onclick = async () => {
    await navigator.clipboard.writeText($("messages").innerText);
    $("note").textContent = "已复制";
};
const eventLabels = {
    "guard.allow": "安全检查通过",
    "guard.rejected": "安全拦截",
    "action.completed": "执行完成",
    "action.rejected": "动作被拒绝",
    "action.failed": "执行失败",
    "action.cancelled": "动作取消",
    "observation.updated": "观测更新",
    "task.started": "任务开始",
    "task.ended": "任务结束",
    "task.failed": "任务失败",
    "human.takeover": "人工接管",
    "human.release": "释放接管",
};
const toolLabels = {
    get_body_state: "读取身体状态",
    check_reachability: "检查可达性",
    detect_objects_vision: "视觉检测",
    search_experience: "检索经验",
    move_to_pose: "移动末端",
    open_gripper: "打开夹爪",
    close_gripper: "闭合夹爪",
};
function eventView(rows) {
    const key = JSON.stringify([state.events, state.dropped, state.active_run]);
    if (lastEvents === key) return;
    lastEvents = key;
    const open = new Map(
        [...rows.querySelectorAll("details")].map((d) => [
            d.dataset.group,
            d.open,
        ]),
    );
    const y = rows.scrollTop;
    const tasks = new Map();
    for (const e of state.events.slice().reverse()) {
        const id = e.run || e.task || "system";
        if (!tasks.has(id)) tasks.set(id, []);
        tasks.get(id).push(e);
    }
    $("count").textContent =
        tasks.size + " 组" + (state.dropped ? " · 丢失 " + state.dropped : "");
    rows.replaceChildren();
    if (!tasks.size)
        rows.append(node("p", "暂无事件，执行任务后会在这里显示。", "muted"));
    const alert = (e) =>
        /reject|fail|cancel|deny|error|pause|takeover/.test(e.name);
    for (const [id, items] of tasks) {
        const task = node("details", "", "unit");
        task.dataset.group = id;
        task.open = open.get(id) ?? rows.childElementCount === 0;
        const title = node("summary"),
            question = state.messages.find(
                (m) => m.role === "user" && m.run === id,
            )?.text;
        const label =
            question || (id === "system" ? "系统事件" : "任务 " + id.slice(-6));
        const name = node("b", label, "unitName");
        name.title = label;
        const issues = items.filter(alert);
        const tag = issues.length
            ? "需关注"
            : state.active_run === id
              ? "执行中"
              : items.some((e) => e.name === "task.ended")
                ? "已结束"
                : "记录";
        title.append(
            name,
            node("span", tag, issues.length ? "pill warn" : "pill"),
        );
        task.append(title);
        const actions = new Map();
        const lifecycle = [],
            checks = [];
        for (const e of items) {
            if (["task.started", "task.ended"].includes(e.name)) {
                lifecycle.push(e);
                continue;
            }
            if (e.name === "guard.allow" && !e.action) {
                checks.push(e);
                continue;
            }
            const k = JSON.stringify([id, e.robot, e.action || "seq" + e.seq]);
            if (!actions.has(k)) actions.set(k, []);
            actions.get(k).push(e);
        }
        task.append(
            node(
                "p",
                new Set(items.map((e) => e.robot).filter(Boolean)).size +
                    " 台机器人 · " +
                    items.length +
                    " 条事件",
                "subline",
            ),
        );
        if (checks.length) actions.set(id + ":checks", checks);
        if (lifecycle.length) actions.set(id + ":lifecycle", lifecycle);
        for (const [k, group] of actions) {
            const category =
                group === checks
                    ? "安全检查"
                    : group === lifecycle
                      ? "任务起止"
                      : null;
            const step = node("details", "", "step"),
                head = node("summary");
            step.dataset.group = k;
            step.open = open.get(k) ?? false;
            const latest = group.find(alert) || group[0];
            const tool = group.find((e) => e.tool)?.tool;
            const status = eventLabels[latest.name] || latest.name;
            const text = node("span", "", "stepText");
            text.append(
                node("b", category || toolLabels[tool] || tool || status),
                node(
                    "span",
                    category
                        ? group.length + " 条记录"
                        : [latest.robot, tool ? status : ""]
                              .filter(Boolean)
                              .join(" · "),
                    "subline",
                ),
            );
            head.append(
                node("span", "", alert(latest) ? "dot warn" : "dot"),
                text,
            );
            step.append(head);
            for (const e of group.slice().reverse()) {
                step.append(
                    node(
                        "p",
                        (e.robot || "系统") +
                            " #" +
                            e.seq +
                            "  +" +
                            (e.at - items.at(-1).at) +
                            " ms" +
                            "  " +
                            (eventLabels[e.name] || e.name) +
                            "\n" +
                            [e.name, e.tool].filter(Boolean).join(" · "),
                        "trace",
                    ),
                );
            }
            if (latest.action)
                step.append(node("p", "动作 ID · " + latest.action, "trace"));
            task.append(step);
        }
        rows.append(task);
    }
    rows.scrollTop = y;
}
function metric(label, value) {
    const el = node("div", "", "metric");
    el.append(node("span", label), node("b", value));
    return el;
}
function info() {
    if (!state) return;
    const rows = $("rows");
    $("bots").className = events ? "" : "on";
    $("logs").className = events ? "on" : "";
    $("search").hidden = events;
    if (events) return eventView(rows);
    lastEvents = "";
    const q = $("search").value.trim().toLowerCase();
    const entries = Object.entries(state.robots);
    let visible = 0;
    for (const [id, r] of entries) {
        let d = $("row-" + id);
        if (!d) {
            d = node("details", "", "unit");
            d.id = "row-" + id;
            const head = node("summary");
            head.append(node("b", id, "unitName"), node("span", "", "pill"));
            d.append(head, node("div", "", "readout"));
            rows.append(d);
        }
        d.hidden = ![id, r.body, r.holding].join(" ").toLowerCase().includes(q);
        if (!d.hidden) visible++;
        const tag = d.querySelector(".pill");
        tag.textContent = r.unavailable ? "数据不可用" : r.station || (r.holding ? "持有 " + r.holding : ("holding" in r ? "空爪" : r.body));
        tag.classList.toggle("held", Boolean(r.holding));
        const detail = d.querySelector(".readout");
        const stamp = JSON.stringify(r);
        if (detail.dataset.stamp === stamp) continue;
        detail.dataset.stamp = stamp;
        detail.replaceChildren(node("p", r.body, "subline"));
        for (const sig of meta.displays[id]) {
            const line = node("div", "", "metrics");
            const raw=r[sig.field];
            if (raw==null) line.append(node("span","暂无数据"));
            else [raw].flat().forEach((x,i)=>line.append(metric(sig.axes?.[i] || String(i+1),(x*sig.scale).toFixed(2))));
            detail.append(node("h5", [sig.label,sig.frame,sig.unit].filter(Boolean).join(" · ")),line);
        }
    }
    $("count").textContent = q
        ? visible + " / " + entries.length + " 台"
        : entries.length + " 台";
}
$("search").oninput = info;
function changeTab(v) {
    events = v;
    lastEvents = "";
    $("rows").replaceChildren();
    info();
}
$("bots").onclick = () => changeTab(false);
$("logs").onclick = () => changeTab(true);
function controls() {
    const allowed = online && state?.writer && !pending;
    const reviewing = !!replay || seeking;
    $("send").disabled =
        reviewing ||
        (input.value.startsWith("/")
            ? !online || pending
            : !allowed || state.busy || state.manual || state.paused);
    for (const btn of $("accessList").querySelectorAll("button")) {
        btn.disabled = reviewing || !allowed;
        btn.setAttribute(
            "aria-checked",
            String(
                state.robots[btn.dataset.robot][
                    btn.dataset.signal ? "signals" : "cameras"
                ].includes(btn.dataset.signal || btn.dataset.camera),
            ),
        );
    }
    $("takeover").disabled = !allowed || state.manual;
    $("release").hidden = !state?.manual;
    $("resume").hidden = !state?.paused || state?.manual;
    $("release").disabled = $("resume").disabled =
        reviewing || !allowed || state.busy;
    $("hero").classList.toggle("stale", !online || state.renderer_error);
    $("connection").textContent = !online
        ? "连接中断"
        : state.renderer_error
          ? "渲染异常"
          : state.writer
            ? "●　仿真已连接"
            : "只读 · 其他页面持有控制权";
    if (!online) $("messages").querySelector(".thinking")?.remove();
    $("connection").className = online ? "mint" : "";
    $("mode").textContent = !online
        ? "状态未知"
        : state.manual
          ? "人工接管"
          : state.paused
            ? "等待恢复"
            : state.busy
              ? "任务执行中"
              : "仿真就绪";
}
function initAccess() {
    for (const robot of Object.keys(state.robots)) {
        const group = node("div", "", "accessGroup");
        group.append(node("b", robot));
        for (const [key, source] of sources) {
            if (!source.camera || source.id !== robot) continue;
            const camera = meta.camera_owners[key][1];
            const toggle = button(source.name.split(" · ").at(-1), async () => {
                const current = state.robots[robot].cameras;
                const cameras = current.includes(camera)
                    ? current.filter((n) => n !== camera)
                    : [...current, camera];
                await command("camera_access", undefined, { robot, cameras });
            });
            toggle.dataset.robot = robot;
            toggle.dataset.camera = camera;
            toggle.setAttribute("role", "switch");
            group.append(toggle);
        }
        for (const key of state.robots[robot].groups) {
            const label = meta.displays[robot].filter(s=>s.group===key).map(s=>s.label).join(" / ") || key;
            const toggle = button(label, async () => {
                const current = state.robots[robot].signals;
                const signals = current.includes(key)
                    ? current.filter((n) => n !== key)
                    : [...current, key];
                await command("signal_access", undefined, { robot, signals });
            });
            toggle.dataset.robot = robot;
            toggle.dataset.signal = key;
            toggle.setAttribute("role", "switch");
            group.append(toggle);
        }
        $("accessList").append(group);
    }
}
async function command(action, text, extra = {}) {
    if ((replay || seeking) && action !== "takeover") return false;
    if (!online || pending || !state.writer) return false;
    pending = true;
    controls();
    try {
        const ack = await api("command", {
            action,
            ...extra,
            text,
            revision: state.revision,
            channel: active.id,
        });
        liveState.revision = Math.max(liveState.revision, ack.revision);
        state.revision = liveState.revision;
        $("note").textContent = "";
        return true;
    } catch (e) {
        $("note").textContent = e.message + " · 不会自动重试";
        return false;
    } finally {
        pending = false;
        controls();
    }
}
for (const a of ["takeover", "release", "resume"])
    $(a).onclick = () => command(a);
async function send() {
    if (!online || pending) return;
    const q = input.value.trim(),
        s = active;
    if (!q || q === "/") {
        palette();
        return;
    }
    $("menu").hidden = true;
    if (q === "/focus" || q === "/move") {
        input.value = q + " ";
        palette(input.value);
        return;
    }
    if (q.startsWith("/")) {
        if (local(q)) return;
        const control = {
            "/takeover all": "takeover",
            "/release": "release",
            "/resume": "resume",
        }[q];
        if (control) {
            if (await command(control)) input.value = "";
            return;
        }
        if (
            !(
                meta.commands.includes(q)
            ) &&
            !/^\/(state$|move\s)/.test(q)
        ) {
            $("note").textContent = "未知指令，输入 /help 查看用法";
            return;
        }
    }
    if ($("send").disabled) return;
    if (await command("task", q)) {
        if (active === s) input.value = "";
        s.draft = "";
        if (s.name === "新会话") {
            s.name = q.slice(0, 24);
            $("name").textContent = active.name;
            list();
        }
    }
}
$("form").onsubmit = (e) => {
    e.preventDefault();
    send();
};
let focusId = "",
    cursor = 0;
const commands = [
    ["查看", "/robots", "机器人列表与持物状态"],
    ["查看", "/body", "查看选中机器人的身体与关节"],
    ["查看", "/sensors", "查看相机与数值传感器"],
    ["查看", "/scene", "当前场景与可用工具"],
    ["查看", "/events", "打开实时事件"],
    ["查看", "/model", "当前模型与调用模式"],
    ["查看", "/plugins", "查看插件目录"],
    ...Object.entries(pages).map(([page, label]) => [
        "工作空间",
        "/" + page,
        label,
    ]),
    ["控制", "/focus", "选择要查看的机器人"],
    ["控制", "/state", "读取机器人状态"],

    ["控制", "/takeover all", "接管全部机器人"],
    ["控制", "/release", "释放人工接管"],
    ["控制", "/resume", "恢复已暂停的会话"],
    ["会话", "/new", "新建对话"],
    ["会话", "/copy", "复制当前对话"],
    ["会话", "/sidebar", "展开或收起左栏"],
    ["会话", "/help", "查看指令与快捷键"],
];
function showLeft() {
    body.classList.remove("hideL", "zoom");
}
function local(q) {
    const [verb, arg, ...extra] = q.split(/\s+/);
    if (
        meta.commands.includes(verb) || !commands.some(([, name]) => name.split(" ")[0] === verb) ||
        [
            "/survey",
            "/look",
            "/move",
            "/state",
            "/takeover",
            "/release",
            "/resume",
        ].includes(verb)
    )
        return false;
    const id = arg || focusId,
        r = state.robots[id];
    if (
        extra.length ||
        (arg && !["/body", "/sensors", "/focus"].includes(verb)) ||
        (["/body", "/sensors", "/focus"].includes(verb) &&
            (!Object.hasOwn(state.robots, id) || (verb === "/focus" && !arg)))
    ) {
        $("note").textContent = "参数无效，输入 /help 查看用法";
        return true;
    }
    input.value = "";
    $("note").textContent = "";
    if (verb === "/new") $("new").click();
    else if (verb === "/copy") $("copy").click();
    else if (verb === "/sidebar") $("fold").click();
    else {
        showLeft();
        if (Object.hasOwn(pages, verb.slice(1))) libraryPage(verb.slice(1));
        if (verb === "/scene") $("workspace").click();
        if (verb === "/robots" || verb === "/events" || verb === "/focus") {
            if (verb === "/focus") focusId = id;
            $("search").value = verb === "/focus" ? id : "";
            changeTab(verb === "/events");
            if (verb === "/focus") $("row-" + id).open = true;
            $("info").scrollIntoView({ block: "nearest" });
        }
        if (verb === "/plugins") $("plugins").click();
        if (verb === "/model")
            inspect("当前模型", [
                ["模型", meta.model || "未启用"],
                ["调用模式", $("model").textContent],
            ]);
        if (verb === "/body")
            inspect(id, [
                ["机体", r.body],
                ...meta.displays[id].map(s=>[[s.label,s.frame,s.unit].filter(Boolean).join(" · "),r[s.field]==null ? "暂无数据" : [r[s.field]].flat().map(x=>(x*s.scale).toFixed(2)).join(" / ")]),
                ["状态", r.station || (r.unavailable ? "不可用" : "已连接")],
            ]);
        if (verb === "/sensors")
            inspect(
                id,
                [...sources]
                    .filter(([, s]) => s.id === id)
                    .map(([k, s]) => [
                        s.name,
                        s.camera
                            ? k +
                              " · " +
                              (r.cameras.includes(meta.camera_owners[k]?.[1])
                                  ? "允许"
                                  : "屏蔽")
                            : s.unit + " · 数值 / 曲线",
                    ]),
            );
        if (verb === "/help") {
            const content = inspect("指令", [
                ["快捷键", "↑ ↓ 选择 · Tab 补全 · Enter 确认 · Esc 关闭"],
            ]);
            for (const category of new Set(commands.map((c) => c[0]))) {
                const items = commands.filter((c) => c[0] === category);
                const group = foldGroup(
                    category,
                    items.length,
                    category === "查看",
                );
                for (const [, cmd, desc] of items) {
                    const item = node("div", "", "fact");
                    item.append(
                        node("h4", cmd),
                        node(
                            "p",
                            cmd === "/move" ? "/move 机器人 x y z · 米" : desc,
                        ),
                    );
                    group.append(item);
                }
                content.append(group);
            }
        }
    }
    return true;
}
function palette(query = "") {
    if (!online) return;
    const menu = $("menu");
    menu.replaceChildren();
    cursor = 0;
    const value = query.trimStart().toLowerCase();
    const args = value.match(/^\/(body|sensors|focus|move)\s+(\S*)$/);
    let group = "";
    const items = args
        ? Object.keys(state.robots)
              .filter((id) => id.startsWith(args[2]) && (args[1]!=="move" || meta.robot_tools[id].move_to_pose))
              .map((id) => [
                  "选择机器人",
                  "/" + args[1] + " " + id,
                  state.robots[id].body,
              ])
        : commands.filter(
              ([, cmd, desc]) =>
                  cmd.startsWith(value) || desc.includes(value.slice(1)),
          );
    for (const [kind, cmd, desc] of items) {
        if (group !== kind) {
            group = kind;
            menu.append(node("small", kind));
        }
        const b = button("", () => {
            input.value =
                cmd + (cmd === "/focus" || cmd.startsWith("/move") ? " " : "");
            input.focus();
            menu.hidden = true;
            if (input.value === "/focus " || input.value === "/move ")
                palette(input.value);
            else if (cmd.startsWith("/move "))
                $("note").textContent = "请补充 x y z（米），确认后发送";
            else if (kind !== "控制") local(cmd);
        });
        b.dataset.cmd = cmd;
        b.append(node("code", cmd), node("span", desc));
        menu.append(b);
    }
    menu.hidden = !items.length;
    menu.querySelector("button")?.classList.add("on");
}
input.onkeydown = (e) => {
    if (e.isComposing || e.shiftKey) return;
    const menu = $("menu"),
        items = [...menu.querySelectorAll("button")];
    if (!menu.hidden && items.length) {
        if (["ArrowDown", "ArrowUp"].includes(e.key)) {
            e.preventDefault();
            items[cursor].classList.remove("on");
            cursor =
                (cursor + (e.key === "ArrowDown" ? 1 : -1) + items.length) %
                items.length;
            items[cursor].classList.add("on");
            items[cursor].scrollIntoView({ block: "nearest" });
            return;
        }
        if (e.key === "Tab") {
            e.preventDefault();
            input.value = items[cursor].dataset.cmd + " ";
            palette(input.value);
            return;
        }
        if (
            e.key === "Enter" &&
            input.value.trim() !== items[cursor].dataset.cmd
        ) {
            e.preventDefault();
            items[cursor].click();
            return;
        }
    }
    if (e.key === "Enter") {
        e.preventDefault();
        send();
    }
};
input.oninput = () => {
    if (input.value.startsWith("/")) palette(input.value);
    else $("menu").hidden = true;
    controls();
};
$("help").onclick = () => {
    if ($("menu").hidden) {
        palette();
        input.focus();
    } else $("menu").hidden = true;
};
document.addEventListener("click", (e) => {
    for (const d of document.querySelectorAll(".pop"))
        if (
            !e.composedPath().includes(d) ||
            e.target.closest("#sources,header button,aside button")
        )
            d.open = false;
    if (!e.composedPath().includes($("form"))) $("menu").hidden = true;
});
document.onkeydown = (e) => {
    if (e.key === "Escape") {
        document.querySelectorAll(".pop").forEach((d) => (d.open = false));
        $("menu").hidden = $("edit").hidden = true;
    }
};
function commandLabel(cmd) {
    return ({"/look":"原地观察","/survey":"移动巡看并汇总"})[cmd] || cmd;
}
function init() {
    if(Object.values(meta.robot_tools).some(t=>t.move_to_pose))
        commands.push(["控制","/move","移动机器人 · 基座坐标，米"]);
    for(const cmd of meta.commands)
        commands.unshift(["工位",cmd,commandLabel(cmd)]);
    $("path").textContent = " /　" + meta.workspace + "　 /　" + meta.scene;
    $("space").textContent = meta.workspace;
    $("sceneLabel").textContent = meta.scene + " · " + meta.tools + " 个工具";
    $("model").textContent = meta.model
        ? meta.model + " · 在线计费"
        : "本地指令";
    management();
    const ids = [...new Set(state.messages.map((m) => m.channel))].reverse();
    sessions = ids.map((id) =>
        session(
            id,
            state.messages.find((m) => m.channel === id)?.text.slice(0, 24),
        ),
    );
    if (!sessions.length) sessions = [session()];
    select(sessions[0]);
    initSources();
    initAccess();
    focusId = Object.keys(state.robots)[0];
}
async function poll() {
    try {
        const fresh = !meta;
        if (fresh) {
            meta = await api("meta");
            try {
                sessionStorage.setItem("studio-key", auth);
            } catch {}
        }
        const next = await api("state");
        if (!liveState || next.revision >= liveState.revision) liveState = next;
        state = liveState;
        if (!active) init();
        if (!online) $("note").textContent = "";
        online = true;
        lastSeen = Date.now();
        showSnapshot();
        messages();
    } catch (e) {
        online = false;
        $("note").textContent = e.message;
    }
    controls();
    if ($("access").hidden)
        setTimeout(poll, online ? (state.busy ? 75 : 220) : 1800);
}
setInterval(() => {
    if (online && Date.now() - lastSeen > 3000) {
        online = false;
        controls();
    }
}, 500);
setInterval(video, 48);
const defaults = { l: 17, r: 30, v: 70, c: 62 },
    key = "studio-split-v4";
let layout = { ...defaults };
try {
    const stored = JSON.parse(localStorage.getItem(key));
    if (
        stored &&
        Object.keys(defaults).every((k) => Number.isFinite(stored[k]))
    )
        layout = stored;
} catch {}
const clamp = (x, a, b) => Math.max(a, Math.min(b, x));
function apply() {
    if (innerWidth <= 900) return;
    const w = Math.max(901, innerWidth),
        h = Math.max(642, innerHeight - 98);
    layout.l = clamp(layout.l, 17000 / w, Math.min(32, 100 - 69400 / w));
    layout.r = clamp(
        layout.r,
        28600 / w,
        Math.min(48, 100 - layout.l - 40800 / w),
    );
    layout.v = clamp(layout.v, 19300 / h, 100 - 16800 / h);
    layout.c = clamp(layout.c, 28, 75);
    for (const [k, x] of Object.entries(layout))
        body.style.setProperty("--" + k, x + "%");
    try {
        localStorage.setItem(key, JSON.stringify(layout));
    } catch {}
}
function resize(id, dx, dy, start) {
    layout = { ...start };
    const x = (dx * 100) / document.querySelector("main").clientWidth,
        y = (dy * 100) / document.querySelector("section").clientHeight;
    if (id === "left")
        layout.l = Math.min(start.l + x, 100 - start.r - 40800 / innerWidth);
    if (id === "right") layout.r += x;
    if (id === "upper") layout.v += y;
    if (id === "lower") layout.c += y;
    apply();
}
for (const [id, label] of Object.entries({
    left: "导航栏宽度",
    right: "对话栏宽度",
    upper: "仿真高度",
    lower: "左侧会话高度",
})) {
    const d = $(id);
    d.tabIndex = 0;
    d.role = "separator";
    d.title = "拖动调整" + label + "，双击复位";
    d.setAttribute("aria-label", label);
    d.setAttribute(
        "aria-orientation",
        d.classList.contains("horizontal") ? "horizontal" : "vertical",
    );
    d.onpointerdown = (e) => {
        if (e.button !== 0) return;
        const start = { ...layout };
        d.setPointerCapture(e.pointerId);
        d.classList.add("drag");
        body.classList.add("dragging");
        d.onpointermove = (m) =>
            resize(id, m.clientX - e.clientX, m.clientY - e.clientY, start);
    };
    d.onlostpointercapture = () => {
        d.onpointermove = null;
        body.classList.remove("dragging");
        d.classList.remove("drag");
    };
    d.ondblclick = () => {
        if (["left", "right"].includes(id)) {
            layout.l = defaults.l;
            layout.r = defaults.r;
        } else {
            if (id === "lower") layout.c = defaults.c;
            else layout.v = defaults.v;
        }
        apply();
    };
    d.onkeydown = (e) => {
        if (e.key.startsWith("Arrow")) {
            e.preventDefault();
            resize(
                id,
                { ArrowLeft: -16, ArrowRight: 16 }[e.key] || 0,
                { ArrowUp: -16, ArrowDown: 16 }[e.key] || 0,
                layout,
            );
        }
    };
}
$("reset").onclick = () => {
    body.className = "";
    layout = { ...defaults };
    apply();
};
$("fold").onclick = () => body.classList.toggle("hideL");
$("hideChat").onclick = () => body.classList.toggle("hideR");
$("zoom").onclick = () => body.classList.toggle("zoom");
window.onresize = apply;
apply();
if (auth) poll();
else reconnect("当前页面缺少访问凭据，尚未连接仿真服务。");
