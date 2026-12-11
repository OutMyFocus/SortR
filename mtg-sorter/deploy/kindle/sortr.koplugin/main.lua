--[[--
SortR panel: a control panel for the SortR card sorter, as a KOReader plugin for a
Kindle propped next to the machine.

Tools menu > SortR panel (or the "SortR" book in the Kindle library, which starts KOReader
straight into the panel). It logs in to the SortR website once, then shows what the machine
is doing with big buttons: Start sorting, Stop, Home, and Look again / Unread bin / Stop when
a card waits on the bed. Under them: this run's counts and bins, machine health and the
collection. The screen stays on while the panel is open.

Files: sortrlogic.lua (what to show; tested on a computer), sortrapi.lua (the website
calls), this file (the screen).
--]]--

local Api = require("sortrapi")         -- these two live next to this file: the plugin's
local Logic = require("sortrlogic")     -- folder is only on the path while main.lua loads

local Blitbuffer = require("ffi/blitbuffer")
local ButtonTable = require("ui/widget/buttontable")
local DataStorage = require("datastorage")
local Device = require("device")
local Dispatcher = require("dispatcher")
local Font = require("ui/font")
local FrameContainer = require("ui/widget/container/framecontainer")
local Geom = require("ui/geometry")
local InfoMessage = require("ui/widget/infomessage")
local InputContainer = require("ui/widget/container/inputcontainer")
local LuaSettings = require("luasettings")
local MultiInputDialog = require("ui/widget/multiinputdialog")
local NetworkMgr = require("ui/network/manager")
local Size = require("ui/size")
local TextBoxWidget = require("ui/widget/textboxwidget")
local UIManager = require("ui/uimanager")
local VerticalGroup = require("ui/widget/verticalgroup")
local VerticalSpan = require("ui/widget/verticalspan")
local WidgetContainer = require("ui/widget/container/widgetcontainer")
local lfs = require("libs/libkoreader-lfs")
local logger = require("logger")
local _ = require("gettext")
local Screen = Device.screen

local SETTINGS_FILE = DataStorage:getSettingsDir() .. "/sortr.lua"
-- The "SortR" book in the Kindle library makes this file, then starts KOReader.
local AUTOSTART_FLAG = DataStorage:getSettingsDir() .. "/sortr.autostart"
local HEALTH_EVERY = 60     -- seconds between looks at the machine's health
local HOME_EVERY = 300      -- and at the collection

local function keepAwake(on)
    if Device:isKindle() then
        os.execute("lipc-set-prop com.lab126.powerd preventScreenSaver " .. (on and "1" or "0"))
    end
end

-- --- The full-screen panel ----------------------------------------------------------

local Panel = InputContainer:extend{
    settings = nil,
}

function Panel:init()
    self.width, self.height = Screen:getWidth(), Screen:getHeight()
    self.covers_fullscreen = true -- hint for UIManager:_repaint()
    self.dimen = Geom:new{ x = 0, y = 0, w = self.width, h = self.height }
    self.poll = function() self:refresh() end
    self.status, self.err, self.health, self.home = nil, nil, nil, nil
    self.health_at, self.home_at = 0, 0
    self.note = _("Connecting…")
    self.shown = nil
    self:render()
end

--- Builds the screen from what is known now; only repaints when something changed.
function Panel:render()
    local head
    if self.note then
        head = { mode = "note", title = self.note, detail = "" }
    else
        head = Logic.headline(self.status, self.err)
    end
    local body = Logic.body(self.status, self.health, self.home, os.time())
    local rows = head.mode == "note" and {} or Logic.buttons(head)
    local signature = head.mode .. "|" .. head.title .. "|" .. head.detail .. "|" .. body
    if signature == self.shown then
        return
    end
    self.shown = signature

    local pad = Size.padding.fullscreen
    local inner = self.width - 2 * pad
    local big_h = math.floor(self.height * 0.13)
    local buttons = {}
    for _, row in ipairs(rows) do
        local line = {}
        for _, b in ipairs(row) do
            local action = b.action
            table.insert(line, {
                text = b.text,
                font_size = 34,
                font_bold = true,
                height = big_h,
                callback = function() self:press(action) end,
            })
        end
        table.insert(buttons, line)
    end
    table.insert(buttons, {
        { text = _("Refresh"), font_size = 22, callback = function() self:press("refresh") end },
        { text = _("Log in"), font_size = 22, callback = function() self:askLogin() end },
        { text = _("Close"), font_size = 22, callback = function() self:onClose() end },
    })

    local group = VerticalGroup:new{
        align = "left",
        TextBoxWidget:new{
            text = head.title,
            face = Font:getFace("tfont", 44),
            width = inner,
        },
    }
    if head.detail ~= "" then
        table.insert(group, TextBoxWidget:new{
            text = head.detail,
            face = Font:getFace("cfont", 26),
            width = inner,
        })
    end
    table.insert(group, VerticalSpan:new{ width = Size.span.vertical_large * 3 })
    table.insert(group, ButtonTable:new{
        width = inner,
        buttons = buttons,
        zero_sep = true,
        show_parent = self,
    })
    table.insert(group, VerticalSpan:new{ width = Size.span.vertical_large * 3 })
    table.insert(group, TextBoxWidget:new{
        text = body .. "\n\n" .. os.date("%H:%M:%S"),
        face = Font:getFace("cfont", 22),
        width = inner,
    })

    if self[1] then
        self[1]:free()
    end
    self[1] = FrameContainer:new{
        width = self.width,
        height = self.height,
        background = Blitbuffer.COLOR_WHITE,
        bordersize = 0,
        padding = pad,
        group,
    }
    UIManager:setDirty(self, function() return "ui", self.dimen end)
end

function Panel:onShow()
    UIManager:setDirty(self, function() return "ui", self.dimen end)
    keepAwake(true)
    -- Wi-Fi may be off: ask KOReader to turn it on, and look anyway in a moment in case
    -- it never calls back (it doesn't when connected without internet).
    UIManager:scheduleIn(3, self.poll)
    NetworkMgr:runWhenOnline(function()
        if not self.closed then
            self:refresh()
        end
    end)
    return true
end

--- Asks the website what the machine is doing, then again in a few seconds.
function Panel:refresh()
    if self.closed then
        return
    end
    UIManager:unschedule(self.poll)
    local now = os.time()
    local status, err, code = Api:sortStatus()
    self.note = nil
    if code == 401 then
        self.status, self.err = nil, _("Log in to SortR to use the panel")
        self:render()
        self:askLogin()
        return                          -- polling starts again after the login
    end
    self.status, self.err = status, err
    if status then
        if now - self.health_at >= HEALTH_EVERY then
            self.health_at = now
            self.health = Api:health() or self.health
        end
        if now - self.home_at >= HOME_EVERY then
            self.home_at = now
            self.home = Api:home() or self.home
        end
    end
    self:render()
    UIManager:scheduleIn(Logic.poll_seconds(Logic.headline(self.status, self.err)), self.poll)
end

--- A big button was pressed.
function Panel:press(action)
    if self.closed then
        return
    end
    UIManager:unschedule(self.poll)
    if action ~= "refresh" then
        self.note = _("Working…")
        self:render()
        UIManager:forceRePaint()        -- show "Working…" before the website call blocks
        local _, err, code = Api:press(action)
        self.note = nil
        if err and code ~= 401 then
            UIManager:show(InfoMessage:new{ text = tostring(err), timeout = 6 })
        end
    end
    self:refresh()
end

function Panel:askLogin()
    if self.login_dialog then
        return
    end
    UIManager:unschedule(self.poll)
    local dialog
    local function done()
        UIManager:close(dialog)
        self.login_dialog = nil
    end
    dialog = MultiInputDialog:new{
        title = _("Log in to SortR"),
        fields = {
            { description = _("Website"), text = Api.server, hint = "https://mtg.outmyfocus.com" },
            { description = _("Username"), text = self.settings:readSetting("username", ""), hint = _("username") },
            { description = _("Password"), text = "", text_type = "password", hint = _("password") },
        },
        buttons = {
            {
                {
                    text = _("Cancel"),
                    id = "close",
                    callback = function()
                        done()
                        UIManager:scheduleIn(Logic.poll_seconds({ mode = "offline" }), self.poll)
                    end,
                },
                {
                    text = _("Log in"),
                    callback = function()
                        local fields = dialog:getFields()
                        local server = Logic.clean_server(fields[1])
                        local username = tostring(fields[2] or ""):lower():gsub("^%s+", ""):gsub("%s+$", "")
                        if server == "" or username == "" then
                            return
                        end
                        Api.server = server
                        local ok, err = Api:login(username, fields[3])
                        if not ok then
                            UIManager:show(InfoMessage:new{ text = tostring(err), timeout = 6 })
                            return
                        end
                        self.settings:saveSetting("server", server)
                        self.settings:saveSetting("username", username)
                        self.settings:flush()
                        done()
                        self.health_at, self.home_at = 0, 0
                        self:refresh()
                    end,
                },
            },
        },
    }
    self.login_dialog = dialog
    UIManager:show(dialog)
    dialog:onShowKeyboard()
end

function Panel:onCloseWidget()
    self.closed = true
    UIManager:unschedule(self.poll)
    keepAwake(false)
end

function Panel:onClose()
    UIManager:close(self)
    return true
end

-- --- The plugin --------------------------------------------------------------------

local SortR = WidgetContainer:extend{
    name = "sortr",
    is_doc_only = false,
}

function SortR:onDispatcherRegisterActions()
    Dispatcher:registerAction("sortr_panel", { category = "none", event = "ShowSortRPanel",
                                               title = _("SortR panel"), general = true })
end

function SortR:init()
    self:onDispatcherRegisterActions()
    self.ui.menu:registerToMainMenu(self)
    if lfs.attributes(AUTOSTART_FLAG, "mode") == "file" then
        os.remove(AUTOSTART_FLAG)
        UIManager:nextTick(function() self:onShowSortRPanel() end)
    end
end

function SortR:addToMainMenu(menu_items)
    menu_items.sortr_panel = {
        text = _("SortR panel"),
        sorting_hint = "tools",
        callback = function() self:onShowSortRPanel() end,
    }
end

function SortR:onShowSortRPanel()
    local settings = LuaSettings:open(SETTINGS_FILE)
    Api.server = Logic.clean_server(settings:readSetting("server", "https://mtg.outmyfocus.com"))
    Api.cookie = settings:readSetting("cookie")
    Api.on_cookie = function(cookie)
        settings:saveSetting("cookie", cookie)
        settings:flush()
    end
    logger.info("SortR panel: opening for", Api.server)
    UIManager:show(Panel:new{ settings = settings })
    return true
end

return SortR
