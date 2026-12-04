--[[--
Talks to the SortR website (the same calls its pages use). One login cookie, kept by
the panel in koreader/settings/sortr.lua so you log in once.
--]]--

local JSON = require("json")
local Logic = require("sortrlogic")
local http = require("socket.http")
local ltn12 = require("ltn12")
local socket = require("socket")
local socketutil = require("socketutil")

local Api = {
    server = "https://mtg.outmyfocus.com",
    cookie = nil,
    on_cookie = nil,        -- called with the new cookie after a login
}

--- One call. Returns data, or nil, the error text and the HTTP code (401: log in).
function Api:request(method, path, body_table, block_timeout, total_timeout)
    local body = nil
    if body_table then
        -- an empty table would be written as a list ("[]"); the website wants "{}"
        body = next(body_table) == nil and "{}" or JSON.encode(body_table)
    end
    local headers = { ["Accept"] = "application/json" }
    if body then
        headers["Content-Type"] = "application/json"
        headers["Content-Length"] = tostring(#body)
    end
    if self.cookie then
        headers["Cookie"] = self.cookie
    end
    socketutil:set_timeout(block_timeout or 5, total_timeout or 10)
    local sink = {}
    local request = {
        url = self.server .. path,
        method = method,
        headers = headers,
        sink = socketutil.table_sink(sink),
    }
    if body then
        request.source = ltn12.source.string(body)
    end
    local code, resp_headers, status = socket.skip(1, http.request(request))
    socketutil:reset_timeout()
    if resp_headers == nil then
        return nil, "No answer from the website (" .. tostring(status or code) .. "). Is the Wi-Fi on?"
    end
    local cookie = Logic.session_cookie(resp_headers)
    if cookie then
        self.cookie = cookie
        if self.on_cookie then
            self.on_cookie(cookie)
        end
    end
    local data
    local content = table.concat(sink)
    if content ~= "" then
        local ok, result = pcall(JSON.decode, content)
        if ok and type(result) == "table" then
            data = result
        end
    end
    if code == 401 or (data and Logic.val(data.login)) then
        return nil, "Log in first", 401
    end
    if type(code) ~= "number" or code < 200 or code > 299 then
        local message = data and Logic.val(data.error)
        return nil, tostring(message or ("The website answered " .. tostring(code))), code
    end
    return data or {}
end

function Api:login(username, password)
    self.cookie = nil
    local data, err, code = self:request("POST", "/api/login", { username = username, password = password })
    if data and not self.cookie then
        return nil, "Logged in, but the website sent no login cookie"
    end
    return data, err, code
end

function Api:sortStatus()
    return self:request("GET", "/api/machine/sort")
end

--- action: start, stop, home, retry, fallback, decide_stop
function Api:press(action)
    if action == "start" then
        return self:request("POST", "/api/machine/sort", {}, 5, 20)
    elseif action == "stop" then
        return self:request("POST", "/api/machine/sort/stop", {})
    elseif action == "home" then
        return self:request("POST", "/api/machine/home", {}, 5, 20)
    elseif action == "retry" or action == "fallback" then
        return self:request("POST", "/api/machine/sort/decide", { action = action })
    elseif action == "decide_stop" then
        return self:request("POST", "/api/machine/sort/decide", { action = "stop" })
    end
    return nil, "Unknown button"
end

function Api:health()
    return self:request("GET", "/api/machine/health", nil, 5, 12)
end

function Api:home()
    return self:request("GET", "/api/home", nil, 5, 15)
end

return Api
