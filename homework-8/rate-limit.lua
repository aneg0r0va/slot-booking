local limit = 10
local window = 60
local max_clients = 10000

-- lua-load shares this state across the gateway's threads.
local clients = {}
local client_count = 0
local last_cleanup

local function expire(times, cutoff)
    while times[1] and times[1] <= cutoff do
        table.remove(times, 1)
    end
end

local function check_rate(txn)
    local ip = txn.sf:src()
    if not ip then
        return
    end

    local clock = core.now()
    local now = clock.sec + clock.usec / 1000000
    local cutoff = now - window
    if not last_cleanup or now - last_cleanup >= window then
        for client, times in pairs(clients) do
            expire(times, cutoff)
            if #times == 0 then
                clients[client] = nil
                client_count = client_count - 1
            end
        end
        last_cleanup = now
    end

    local times = clients[ip]
    if not times then
        if client_count >= max_clients then
            return
        end
        times = {}
        clients[ip] = times
        client_count = client_count + 1
    end

    expire(times, cutoff)
    if #times >= limit then
        txn:set_var("txn.waf_rate_status", 429)
        return
    end
    times[#times + 1] = now
    txn:set_var("txn.waf_rate_status", 0)
end

core.register_action("booking_waf_rate", { "http-req" }, check_rate)
