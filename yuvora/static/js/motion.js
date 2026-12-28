(function () {
    var root = document.documentElement, on = root.dataset.motion === "on";
    var button = document.getElementById("motion"), rocket = document.getElementById("rocket");
    if (button) {
        button.textContent = on ? "✨ Full motion" : "🌊 Calm motion";
        button.title = on ? "Switch to calm motion" : "Switch to full motion";
        button.setAttribute("aria-pressed", on);
        button.onclick = function () {
            try { localStorage.setItem("motion", on ? "off" : "on"); } catch (e) {}
            location.reload();
        };
    }
    if (rocket) {
        addEventListener("scroll", function () { rocket.hidden = scrollY < 400; }, { passive: true });
        rocket.onclick = function () { scrollTo({ top: 0, behavior: on ? "smooth" : "auto" }); };
    }
    var mouse = { x: -999, y: -999 };
    if (!root.dataset.still) {
    // A ring that chases the mouse and grows over things you can click
    var ring = null, at = { x: 0, y: 0 };
    if (matchMedia("(pointer: fine)").matches) {
        ring = document.createElement("div"); ring.className = "ring-cursor"; ring.hidden = true; document.body.appendChild(ring);
        (function follow() {
            at.x += (mouse.x - at.x) * .2; at.y += (mouse.y - at.y) * .2;
            ring.style.translate = at.x + "px " + at.y + "px";
            requestAnimationFrame(follow);
        })();
    }
    addEventListener("pointermove", function (e) {
        mouse.x = e.clientX; mouse.y = e.clientY;
        if (ring) { ring.hidden = false; ring.classList.toggle("over", !!e.target.closest("a, button, summary, label")); }
    });

    // Typewriter line on the home page
    var typed = document.getElementById("typed");
    if (typed && typed.dataset.words) {
        var words = typed.dataset.words.split("|"), w = 0, n = words[0].length, back = true;
        (function type() {
            n += back ? -1 : 1;
            typed.textContent = words[w].slice(0, n);
            var wait = back ? 40 : 85;
            if (!back && n === words[w].length) { back = true; wait = 1400; }
            else if (back && n === 0) { back = false; w = (w + 1) % words.length; wait = 250; }
            setTimeout(type, wait);
        })();
    }

    // Water ripples: a soft one behind the mouse, three rings on every click
    function ripple(x, y, size, delay, strength) {
        var r = document.createElement("span");
        r.className = "water"; r.setAttribute("aria-hidden", "true");
        r.style.cssText = "left:" + x + "px;top:" + y + "px;width:" + size + "px;height:" + size + "px;margin:" + (-size / 2) + "px";
        document.body.appendChild(r);
        r.animate([{ transform: "scale(.1)", opacity: strength }, { transform: "scale(1)", opacity: 0 }],
                  { duration: 900, delay: delay, easing: "ease-out", fill: "both" }).onfinish = function () { r.remove(); };
    }
    var wet = 0;
    addEventListener("pointermove", function (e) {
        if (e.timeStamp - wet < 110) return;
        wet = e.timeStamp;
        ripple(e.clientX, e.clientY, 70, 0, .55);
    });
    addEventListener("pointerdown", function (e) {
        [0, 140, 280].forEach(function (delay, i) { ripple(e.clientX, e.clientY, 130 + i * 80, delay, .9); });
    });
    // and now and then one spreads across the big card on its own
    setInterval(function () {
        var star = document.querySelector(".tile.star");
        if (document.hidden || !star) return;
        var box = star.getBoundingClientRect();
        if (box.bottom > 0) ripple(box.left + Math.random() * box.width, box.top + Math.random() * box.height, 220, 0, .5);
    }, 2200);
    }
    if (!on) return;

    var colours = ["#ffc531", "#ff5d86", "#2fcb98", "#8f86ff", "#46b8ff"];
    function pick() { return colours[Math.floor(Math.random() * colours.length)]; }

    // Drifting shapes behind the page. They run away from the mouse.
    var sky = document.createElement("canvas"), pen = sky.getContext && sky.getContext("2d"), shapes = [];
    if (pen) {
        sky.id = "sky"; sky.setAttribute("aria-hidden", "true"); document.body.appendChild(sky);
        document.body.style.backgroundColor = "transparent";
        root.style.background = "var(--paper)";
        function size() { sky.width = innerWidth; sky.height = innerHeight; }
        size(); addEventListener("resize", size);
        function shape(x, y, burst) {
            return { x: x, y: y, vx: (Math.random() - .5) * (burst ? 9 : .7), vy: (Math.random() - .5) * (burst ? 9 : .7),
                     r: 5 + Math.random() * (burst ? 6 : 11), a: Math.random() * 6, spin: (Math.random() - .5) * .04,
                     kind: Math.floor(Math.random() * 4), c: pick(), life: burst ? 60 : Infinity };
        }
        for (var i = 0; i < (innerWidth < 600 ? 18 : 46); i++) shapes.push(shape(Math.random() * innerWidth, Math.random() * innerHeight));
        function draw(s) {
            pen.save(); pen.translate(s.x, s.y); pen.rotate(s.a);
            pen.globalAlpha = s.life === Infinity ? .5 : Math.max(s.life / 60, 0);
            pen.strokeStyle = pen.fillStyle = s.c; pen.lineWidth = 2.5; pen.beginPath();
            if (s.kind === 0) { pen.arc(0, 0, s.r, 0, 7); pen.stroke(); }
            else if (s.kind === 1) { pen.strokeRect(-s.r, -s.r, s.r * 2, s.r * 2); }
            else if (s.kind === 2) { pen.moveTo(0, -s.r); pen.lineTo(s.r, s.r); pen.lineTo(-s.r, s.r); pen.closePath(); pen.stroke(); }
            else { pen.font = s.r * 2.4 + "px sans-serif"; pen.fillText("✦", -s.r, s.r); }
            pen.restore();
        }
        (function tick() {
            pen.clearRect(0, 0, sky.width, sky.height);
            shapes = shapes.filter(function (s) { return s.life > 0; });
            shapes.forEach(function (s) {
                var dx = s.x - mouse.x, dy = s.y - mouse.y, d = Math.hypot(dx, dy);
                if (d < 130 && d > 0) { s.x += dx / d * (130 - d) * .06; s.y += dy / d * (130 - d) * .06; }
                s.x += s.vx; s.y += s.vy; s.a += s.spin; s.life--;
                if (s.life === Infinity) { s.x = (s.x + sky.width) % sky.width; s.y = (s.y + sky.height) % sky.height; }
                draw(s);
            });
            requestAnimationFrame(tick);
        })();
        // Every click throws a little burst
        addEventListener("pointerdown", function (e) {
            if (e.target.closest("input, textarea, select")) return;
            for (var i = 0; i < 12; i++) shapes.push(shape(e.clientX, e.clientY, true));
        });
    }

    // Skill bubbles you can drag and throw
    var yard = document.getElementById("playground");
    if (yard) {
        var els = [].slice.call(yard.querySelectorAll(".bubble"));
        yard.classList.add("live");
        var balls = els.map(function (el, i) {
            var b = { el: el, w: el.offsetWidth, h: el.offsetHeight, vx: (Math.random() - .5) * 3, vy: (Math.random() - .5) * 3, held: false, moved: 0 };
            b.x = (i % 4 + .2) * yard.clientWidth / 4.4; b.y = 40 + Math.floor(i / 4) * 55;
            el.addEventListener("pointerdown", function (e) { b.held = true; b.moved = 0; b.lx = e.clientX; b.ly = e.clientY; el.setPointerCapture(e.pointerId); });
            el.addEventListener("pointermove", function (e) {
                if (!b.held) return;
                b.vx = e.clientX - b.lx; b.vy = e.clientY - b.ly; b.x += b.vx; b.y += b.vy; b.lx = e.clientX; b.ly = e.clientY;
                b.moved += Math.abs(b.vx) + Math.abs(b.vy);
            });
            el.addEventListener("pointerup", function () { b.held = false; });
            el.addEventListener("pointercancel", function () { b.held = false; });
            el.addEventListener("click", function (e) { if (b.moved > 6) e.preventDefault(); });
            return b;
        });
        (function bounce() {
            var W = yard.clientWidth, H = yard.clientHeight;
            balls.forEach(function (b) {
                if (!b.held) {
                    b.x += b.vx; b.y += b.vy; b.vx *= .99; b.vy *= .99;
                    if (Math.abs(b.vx) + Math.abs(b.vy) < .8) { b.vx += (Math.random() - .5) * .6; b.vy += (Math.random() - .5) * .6; }
                }
                if (b.x < 0 || b.x > W - b.w) { b.vx *= -1; b.x = Math.max(0, Math.min(b.x, W - b.w)); }
                if (b.y < 30 || b.y > H - b.h) { b.vy *= -1; b.y = Math.max(30, Math.min(b.y, H - b.h)); }
                b.el.style.translate = b.x + "px " + b.y + "px";
            });
            requestAnimationFrame(bounce);
        })();
    }
})();

(function () {
    var root = document.documentElement;
    if (root.dataset.motion !== "on") return;
    var colours = ["#ffc531", "#ff5d86", "#2fcb98", "#8f86ff", "#46b8ff"];
    var icons = ["💸", "🎨", "🎬", "📊", "✍️", "🚀", "⭐", "💡", "📱", "🎧", "🪙", "🎈"];
    function any(list) { return list[Math.floor(Math.random() * list.length)]; }
    function add(tag, cls, text) {
        var el = document.createElement(tag);
        el.className = cls; el.setAttribute("aria-hidden", "true");
        if (text) el.textContent = text;
        document.body.appendChild(el);
        return el;
    }

    [["#ff5d86", "-10vmax", "-10vmax", "30vw", "25vh"], ["#46b8ff", "60vw", "10vh", "-30vw", "30vh"], ["#ffc531", "25vw", "60vh", "25vw", "-35vh"]].forEach(function (c, i) {
        var b = add("div", "blob");
        b.style.cssText = "background:" + c[0] + ";left:" + c[1] + ";top:" + c[2] + ";--dx:" + c[3] + ";--dy:" + c[4] + ";animation-duration:" + (11 + i * 4) + "s";
    });

    // Things floating up. On wide screens they stay at the sides, where you can pop them.
    var popped = 0, score = document.getElementById("score");
    function floaty(rain) {
        if (document.hidden) return;
        var side = (innerWidth - 1120) / 2, safe = side > 60;
        var el = add("span", "floaty" + (safe && !rain ? " pop" : ""), any(icons));
        var x = rain || !safe ? Math.random() * (innerWidth - 40) : (Math.random() < .5 ? 8 : innerWidth - side) + Math.random() * (side - 50);
        if (!safe || rain) el.style.pointerEvents = "none";
        var from = rain ? -60 : innerHeight + 20, to = rain ? innerHeight + 60 : -60, sway = (Math.random() - .5) * 50;
        var move = el.animate([{ transform: "translate(" + x + "px," + from + "px) rotate(0deg)" },
                               { transform: "translate(" + (x + sway) + "px," + (from + to) / 2 + "px) rotate(" + sway * 4 + "deg)" },
                               { transform: "translate(" + x + "px," + to + "px) rotate(0deg)" }],
                              { duration: rain ? 2200 + Math.random() * 1800 : 7000 + Math.random() * 5000, easing: "linear" });
        move.onfinish = function () { el.remove(); };
        el.addEventListener("pointerdown", function () {
            move.pause(); el.textContent = "💥";
            if (score) { score.hidden = false; score.textContent = "Popped: " + (++popped); }
            setTimeout(function () { el.remove(); }, 250);
        });
    }
    setInterval(floaty, innerWidth < 600 ? 1800 : 650);
    for (var i = 0; i < 4; i++) setTimeout(floaty, i * 200);

    // Sparkle trail behind the mouse, everywhere
    var last = 0;
    addEventListener("pointermove", function (e) {
        if (e.timeStamp - last < 45) return;
        last = e.timeStamp;
        var s = add("span", "trail", any(["✦", "●", "✶", "♦"]));
        s.style.cssText = "left:" + e.clientX + "px;top:" + e.clientY + "px;color:" + any(colours);
        s.animate([{ opacity: 1, transform: "scale(1.2)" }, { opacity: 0, transform: "translate(" + (Math.random() - .5) * 40 + "px,45px) scale(.2) rotate(200deg)" }], 800).onfinish = function () { s.remove(); };
    });

    // Shooting stars
    setInterval(function () {
        if (document.hidden) return;
        var c = add("div", "comet"), y = Math.random() * innerHeight * .6;
        c.animate([{ transform: "translate(-160px," + y + "px) rotate(18deg)" }, { transform: "translate(" + (innerWidth + 160) + "px," + (y + innerWidth * .32) + "px) rotate(18deg)" }], 1400).onfinish = function () { c.remove(); };
    }, 2500);

    // A random card shows off every couple of seconds
    setInterval(function () {
        var cards = [].filter.call(document.querySelectorAll(".tile:not(.star)"), function (t) { var r = t.getBoundingClientRect(); return r.bottom > 0 && r.top < innerHeight; });
        if (!cards.length) return;
        var t = any(cards);
        t.classList.add("tada");
        t.addEventListener("animationend", function () { t.classList.remove("tada"); }, { once: true });
    }, 1600);

    // Big outlined words sliding past, above the footer
    var footer = document.querySelector("footer");
    if (footer) {
        var words = document.createElement("div"), line = "EARN ✦ LEARN ✦ CREATE ✦ HUSTLE ✦ ";
        words.className = "words"; words.setAttribute("aria-hidden", "true");
        words.innerHTML = "<div></div><div></div>";
        [].forEach.call(words.children, function (d) { d.textContent = line + line; });
        footer.before(words);
    }

    // Headline letters do a wave, and a coin spins beside it
    var h = document.querySelector(".tile.star h1, .tile.star h2");
    if (h) {
        var text = h.textContent.trim(), n = 0;
        h.setAttribute("aria-label", text); h.textContent = "";
        text.split(" ").forEach(function (word) {
            var w = document.createElement("span"); w.style.whiteSpace = "nowrap"; w.setAttribute("aria-hidden", "true");
            Array.from(word).forEach(function (ch) {
                var l = document.createElement("span"); l.className = "letter"; l.textContent = ch; l.style.animationDelay = (n++ * .06) + "s"; w.appendChild(l);
            });
            h.append(w, " ");
        });
        var starTile = h.closest(".tile");
        if (starTile) {
            var coin = document.createElement("span");
            coin.className = "coin"; coin.textContent = "₹"; coin.setAttribute("aria-hidden", "true");
            starTile.appendChild(coin);
        }
    }

    // Party mode: emoji rain and dancing cards
    var party = document.getElementById("party"), rain = null;
    if (party) {
        party.hidden = false;
        party.setAttribute("aria-pressed", "false");
        party.onclick = function () {
            if (rain) { clearInterval(rain); rain = null; } else { rain = setInterval(function () { floaty(true); floaty(true); }, 160); }
            document.body.classList.toggle("partying", !!rain);
            party.setAttribute("aria-pressed", !!rain);
            party.innerHTML = rain ? "✋ <span>Stop the party</span>" : "🎉 <span>Party mode</span>";
        };
    }
})();
