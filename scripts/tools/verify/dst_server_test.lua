-- Private runner loaded by a single console command. No game globals are installed.
local function start(nonce, expected, source, filename, expected_snapshot)
    local function emit(event, data)
        data = data or {}
        data.event = event
        print("@@DST1|" .. nonce .. "|" .. json.encode_compliant(data) .. "@@")
    end
    local function brief(value)
        local text = tostring(value):gsub("[%z\1-\8\11\12\14-\31]", "?")
        if #text <= 400 then return text end
        return (text:sub(1, 400):gsub("[\192-\255][\128-\191]*$", "")) .. "..."
    end
    -- DST's debug.traceback also prints a LUA ERROR banner. Avoid manufacturing a second failure.
    local function location()
        for level = 2, 12 do
            local info = debug.getinfo(level, "Sl")
            if not info then break end
            if info.source == "@" .. filename then
                return filename .. ":" .. info.currentline
            end
        end
        return filename
    end
    local function problem(code, detail)
        emit("ERROR", {code = code, detail = brief(detail)})
    end
    if not (TheWorld and TheWorld.ismastersim and TheWorld.ismastershard and TheNet:IsDedicated()) then
        return problem("wrong_world", "expected dedicated Master")
    end
    if ThePlayer ~= nil or #AllPlayers > 0 then
        return problem("unexpected_player", "requires an empty server")
    end
    for _, id in ipairs(ModManager.enabledmods) do
        if not expected[id] then return problem("unexpected_mod", id) end
    end
    for id, conf in pairs(expected) do
        local mod = ModManager:GetMod(id)
        if not mod or mod.modinfo.failed or not KnownModIndex:IsModEnabledAny(id) then
            return problem("mod_not_loaded", id)
        end
        for name, value in pairs(conf.configuration_options) do
            if GetModConfigData(name, id) ~= value then
                return problem("config_mismatch", id .. "." .. name)
            end
        end
    end
    local session = TheNet:GetSessionIdentifier()
    local snapshot = TheNet:GetWorldSessionFile(session)
    emit("READY", {snapshot = snapshot, session = session})
    -- The host validates READY concurrently. Never run the user script on a fallback save.
    if expected_snapshot and (snapshot ~= expected_snapshot or
        session ~= expected_snapshot:match("^session/([^/]+)/")) then return end
    local count, failed, finished = 0, 0, false
    local waiting, async, done = false, false, false
    local t = {shard = "Master"}
    local function check(ok, name, actual, want)
        assert(not done and not finished, "assertion after done")
        count = count + 1
        local data = {name = brief(name or count), passed = not not ok}
        if not ok then
            failed = failed + 1
            data.actual, data.expected = brief(actual), brief(want)
            data.at = location()
        end
        emit("ASSERT", data)
        if not ok then error("assertion failed", 0) end
    end
    function t.ok(condition, name) check(condition, name, condition, true) end
    function t.eq(actual, want, name) check(actual == want, name, actual, want) end
    function t.done()
        assert(async and not waiting and not done and not finished, "invalid t.done")
        done = true
    end
    local function run(fn)
        if finished then return end
        local ok, err = xpcall(function() fn(t) end, function(e)
            local msg, at = brief(e), location()
            if msg:sub(1, #at) == at then return msg end
            return at .. ": " .. msg
        end)
        if not ok and failed == 0 then
            finished = true
            return problem("script_error", err)
        end
        if failed == 0 and waiting then return end
        finished = true
        if failed == 0 and async and not done then return problem("missing_done", "call t.done()") end
        emit("DONE", {count = count, failed = failed})
    end
    function t.wait(seconds, fn)
        assert(not waiting and not done and not finished, "only one pending t.wait allowed")
        assert(type(fn) == "function" and type(seconds) == "number" and seconds >= 0 and seconds < math.huge)
        async, waiting = true, true
        TheWorld:DoTaskInTime(seconds, function()
            waiting = false
            run(fn)
        end)
    end
    emit("BEGIN")
    if not source then return run(function() end) end
    local fn, err = loadstring("local t = ...; " .. source, "@" .. filename)
    if not fn then return problem("script_error", err) end
    run(fn)
end
