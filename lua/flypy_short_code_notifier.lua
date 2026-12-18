local common = require("flypy_common")

local option = "flypy_short_code_notify"
local secondary_option = "flypy_enable_2nd_short"
local phrase_length = 4
local phrase_timeout = 3
local markup = { ["&"] = "&amp;", ["<"] = "&lt;", [">"] = "&gt;" }

local function shell_quote(text)
  return "'" .. text:gsub("'", "'\\''") .. "'"
end

local function load_routes()
  local file = io.open(rime_api:get_user_data_dir() .. "/flypy.short-codes.tsv", "r")
  if not file then return {} end
  local routes = {}
  for line in file:lines() do
    local word, key_routes = line:match("^([^\t]+)\t(.+)$")
    if word then routes[word] = key_routes end
  end
  file:close()
  return routes
end

local function best_route(env, word, original, secondary)
  local routes = env.routes[word] or env.routes[original]
  if routes then
    local with_secondary, first_only = routes:match("^([^\t]*)\t([^\t]*)$")
    local route = secondary and with_secondary or first_only
    if route and route ~= "" then return route end
  end
end

local function han_length(word)
  local length = 0
  for _, cp in utf8.codes(word) do
    local han = (cp >= 0x3400 and cp <= 0x4dbf) or (cp >= 0x4e00 and cp <= 0x9fff)
      or (cp >= 0xf900 and cp <= 0xfaff) or (cp >= 0x20000 and cp <= 0x323af)
    length = length + 1
    if not han or length >= phrase_length then return nil end
  end
  return length > 0 and length or nil
end

local function check_phrase(env, word, original, cost, secondary, best)
  local length = han_length(word)
  if not length then
    env.recent = {}
    return best
  end

  local now = os.time()
  if env.last_commit and (now < env.last_commit or now - env.last_commit >= phrase_timeout) then
    env.recent = {}
  end
  env.last_commit = now
  local combined_word, combined_original, combined_cost = word, original, cost
  local combined_length = length
  local keep_from = #env.recent + 1
  for i = #env.recent, 1, -1 do
    local previous = env.recent[i]
    combined_length = combined_length + previous.length
    if combined_length > phrase_length then break end
    if combined_length < phrase_length then keep_from = i end
    combined_word = previous.word .. combined_word
    combined_original = previous.original .. combined_original
    combined_cost = previous.cost + combined_cost
    local route = best_route(env, combined_word, combined_original, secondary)
    if route and combined_cost - #route > (best and best.cost - #best.route or 0) then
      best = { word = combined_word, route = route, cost = combined_cost }
    end
  end

  -- A future commit needs at least one character of room in the window.
  local recent = {}
  for i = keep_from, #env.recent do recent[#recent + 1] = env.recent[i] end
  recent[#recent + 1] = { word = word, original = original, cost = cost, length = length }
  env.recent = recent
  return best
end

local function send_notice(word, route, cost)
  local code, pages, select_key = route:match("^([a-z][a-z;]*['/]?)(=*)([ 1-9]?)$")
  if not code then return end
  local keys = code .. string.rep(" + =", #pages)
  if select_key ~= "" then
    keys = keys .. " + " .. (select_key == " " and "空格" or select_key)
  end
  local body = string.format("「%s」%s（%d 键，本次 %d 键）", word:gsub("[&<>]", markup), keys, #route, cost)
  os.execute("notify-send --app-name=小鹤音形 --urgency=low --expire-time=3000 --transient -- "
    .. shell_quote("更省键的编码") .. " " .. shell_quote(body) .. " >/dev/null 2>&1 &")
end

local function notify(context, env)
  env.just_committed = true
  local input = context.input
  local word = context:get_commit_text()
  if not context:get_option(option) or not input:match("^[a-z][a-z;'/]*$") or word == input then
    env.recent = {}
    return
  end
  local cost = #input
  if input ~= env.typed_on_key then
    local segment = context.composition:back()
    cost = cost + 1 + (segment and math.floor(segment.selected_index / env.page_size) or 0)
  end

  local candidate = context:get_selected_candidate()
  local original = candidate and candidate.text == word and candidate:get_genuine().text or word
  local secondary = context:get_option(secondary_option)
  local route = best_route(env, word, original, secondary)
  local best
  if route and #route < cost and route:match("^[a-z][a-z;]*['/]?") ~= input then
    best = { word = word, route = route, cost = cost }
  end
  best = check_phrase(env, word, original, cost, secondary, best)
  if best then send_notice(best.word, best.route, best.cost) end
end

local function init(env)
  env.routes = load_routes()
  env.recent = {}
  env.page_size = env.engine.schema.page_size
  local context = env.engine.context
  env.connections = {
    context.commit_notifier:connect(function(ctx) notify(ctx, env) end),
    context.update_notifier:connect(function(ctx)
      if ctx.input == "" then
        -- Rime also clears the composition immediately after a normal commit.
        if not env.just_committed then env.recent = {} end
        env.just_committed = false
      end
    end),
    context.unhandled_key_notifier:connect(function(_, key)
      -- Modifier-only keys and key releases do not change the text stream.
      local code = key.keycode
      if not key:release() and not (code >= 0xffe1 and code <= 0xffee) then env.recent = {} end
    end),
    context.option_update_notifier:connect(function(_, name)
      if name == "ascii_mode" or name == "simplification" or name == option or name == secondary_option then
        env.recent = {}
      end
    end),
  }
end

local function fini(env)
  for _, connection in ipairs(env.connections) do connection:disconnect() end
end

local function process(key, env)
  env.typed_on_key = nil
  local keycode = key.keycode
  if keycode >= 39 and keycode <= 122 and not (key:release() or key:ctrl() or key:alt() or key:super()) then
    local character = string.char(keycode)
    local context = env.engine.context
    if character:match("[a-z;'/]") and context.caret_pos == #context.input then
      env.typed_on_key = context.input .. character
    end
  end
  return common.kNoop
end

return { init = init, fini = fini, func = process }
