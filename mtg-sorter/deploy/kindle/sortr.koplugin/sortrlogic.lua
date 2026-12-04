--[[--
What the SortR panel shows, worked out from the website's answers. Nothing in this file
touches the screen or the network, so it can be tested on a computer (tests/test_kindle_plugin.py).

KOReader's JSON reader gives a function where the website sent null, so every value read
from an answer goes through val() first.
--]]--

local Logic = {}

--- nil for a JSON null (a function in KOReader's decoder), else the value.
function Logic.val(x)
    if type(x) == "function" or type(x) == "userdata" then
        return nil
    end
    return x
end
local val = Logic.val

local function num(x)
    return tonumber(val(x)) or 0
end

--- The login cookie out of the answer's headers. LuaSocket joins several Set-Cookie
-- headers with commas and the dates inside them have commas too, so this only looks for
-- the one cookie by name.
function Logic.session_cookie(headers, name)
    name = name or "mtg_session"
    for key, value in pairs(headers or {}) do
        if string.lower(tostring(key)) == "set-cookie" then
            local found = tostring(value):match(name:gsub("%p", "%%%0") .. "=([^;,%s]+)")
            if found and found ~= "" then
                return name .. "=" .. found
            end
        end
    end
    return nil
end

--- "mtg.outmyfocus.com/" -> "https://mtg.outmyfocus.com"
function Logic.clean_server(text)
    local s = tostring(text or ""):gsub("^%s+", ""):gsub("%s+$", "")
    if s == "" then
        return ""
    end
    if not s:match("^https?://") then
        if s:match("^%d+%.%d+%.%d+%.%d+") then
            s = "http://" .. s      -- a LAN address like 10.0.0.247:5000 has no HTTPS
        else
            s = "https://" .. s
        end
    end
    return (s:gsub("/+$", ""))
end

function Logic.cards_sorted(status)
    local n = 0
    for _, t in ipairs(val(status and status.tally) or {}) do
        n = n + num(t.cards)
    end
    return n
end

function Logic.money(value)
    local v = num(value)
    local whole = math.floor(v)
    local cents = math.floor((v - whole) * 100 + 0.5)
    if cents == 100 then
        whole, cents = whole + 1, 0
    end
    local s = tostring(whole)
    local out = s:reverse():gsub("(%d%d%d)", "%1,"):reverse():gsub("^,", "")
    return string.format("CA$%s.%02d", out, cents)
end

function Logic.run_time(started_at, now)
    started_at = tonumber(val(started_at))
    if not started_at then
        return ""
    end
    local s = math.max(0, math.floor((now or os.time()) - started_at + 0.5))
    if s < 60 then
        return s .. " s"
    end
    local m = math.floor(s / 60)
    if m < 60 then
        return m .. " min"
    end
    return math.floor(m / 60) .. " h " .. (m % 60) .. " min"
end

--- The big line and the line under it. mode: "offline", "ready", "sorting", "waiting",
-- "stopped".
function Logic.headline(status, err)
    if err then
        return { mode = "offline", title = "Sorter not reachable", detail = tostring(err) }
    end
    status = status or {}
    local waiting = val(status.waiting)
    if waiting then
        local full = val(waiting.kind) == "full"
        return {
            mode = "waiting",
            full = full,
            title = full and "A bin is full" or "A card needs you",
            detail = val(waiting.message) or val(waiting.name) or "Choose below",
        }
    end
    local n = Logic.cards_sorted(status)
    if val(status.running) then
        return { mode = "sorting", title = "Sorting", detail = n .. (n == 1 and " card so far" or " cards so far") }
    end
    if val(status.done) then
        return { mode = "stopped", title = "Stopped", detail = tostring(status.done) }
    end
    return { mode = "ready", title = "Ready", detail = "Load the hopper and press Start" }
end

--- The big buttons for a mode: rows of { text, action }.
function Logic.buttons(head)
    if head.mode == "waiting" then
        return { {
            { text = head.full and "Carry on" or "Look again", action = "retry" },
            { text = "Unread bin", action = "fallback" },
            { text = "Stop", action = "decide_stop" },
        } }
    elseif head.mode == "sorting" then
        return { { { text = "STOP", action = "stop" } } }
    elseif head.mode == "offline" then
        return { { { text = "Try again", action = "refresh" } } }
    end
    return { {
        { text = "Start sorting", action = "start" },
        { text = "Home", action = "home" },
    } }
end

--- The text under the buttons: this run, bins, health and the collection.
function Logic.body(status, health, home, now)
    local lines = {}
    status = status or {}
    if val(status.running) and val(status.started_at) then
        table.insert(lines, "Running " .. Logic.run_time(status.started_at, now) .. "  ·  "
            .. Logic.money(status.value) .. " saved")
    end
    local warning = val(status.warning)
    if warning and not val(status.waiting) then
        table.insert(lines, "! " .. tostring(warning))
    end
    local c = val(status.counts) or {}
    table.insert(lines, string.format("This run:  %d saved  ·  %d unsure  ·  %d unread  ·  %d jams",
        num(c.saved), num(c.unsure), num(c.unknown), num(c.stuck) + num(c.double)))
    for _, t in ipairs(val(status.tally) or {}) do
        local label = val(t.label)
        local name = "Bin " .. tostring(val(t.bin))
        if label and label ~= name then
            name = name .. " (" .. tostring(label) .. ")"
        end
        table.insert(lines, "   " .. name .. ":  " .. num(t.cards))
    end
    health = val(health)
    if health then
        local parts = { "Health: " .. tostring(val(health.overall) or "unknown") }
        local pi = val(health.pi)
        local temp = pi and tonumber(val(pi.temperature_c))
        if temp then
            table.insert(parts, string.format("Pi %d °C", math.floor(temp + 0.5)))
        end
        table.insert(lines, "")
        table.insert(lines, table.concat(parts, "  ·  "))
        local shown = 0
        for _, p in ipairs(val(health.problems) or {}) do
            local text = val(p.text)
            if text and shown < 3 then
                shown = shown + 1
                table.insert(lines, "   - " .. tostring(text))
            end
        end
    end
    home = val(home)
    local col = home and val(home.collection)
    if col then
        table.insert(lines, "")
        table.insert(lines, string.format("Collection:  %d cards  ·  %d unique  ·  %s",
            num(col.cards), num(col.unique), Logic.money(col.value)))
    end
    return table.concat(lines, "\n")
end

--- Seconds until the next look at the machine.
function Logic.poll_seconds(head)
    if head.mode == "sorting" or head.mode == "waiting" then
        return 5
    elseif head.mode == "offline" then
        return 20
    end
    return 15
end

return Logic
