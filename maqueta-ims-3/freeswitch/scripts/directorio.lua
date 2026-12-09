-- directorio.lua — directorio dinámico de buzones (xml-handler de mod_lua,
-- binding "directory"; ver conf/autoload_configs/lua.conf.xml).
--
-- Fuente de verdad: vas.mailbox en la BD de buzones (MySQL). Un alta o baja en
-- la BD vale al instante para TODAS las réplicas de FreeSWITCH: no hay XML por
-- buzón ni reloadxml. FreeSWITCH guarda el resultado 60 s (cacheable); una baja
-- se aplica de inmediato con `xml_flush_cache id <msisdn> <dominio>`.
--
-- Si el MSISDN no está en la BD (o la BD no está configurada) no se responde
-- nada y FreeSWITCH sigue con el directorio estático (directory/ims.xml, que
-- solo declara el dominio): el buzón no existe.

local dsn = freeswitch.getGlobalVariable("vm_db_dsn") or ""
local user = params:getHeader("user") or ""
local dom = params:getHeader("domain") or ""

if dsn == "" or dom == "" or not user:match("^%d+$") or not dom:match("^[%w%.%-]+$") then
  return
end

local dbh = freeswitch.Dbh(dsn)
if not dbh:connected() then
  freeswitch.consoleLog("ERR", "directorio.lua: sin conexión a la BD de buzones\n")
  return
end

local row
dbh:query("SELECT estado, cuota_seg FROM vas.mailbox WHERE msisdn = '" .. user .. "'",
  function(r) row = r end)
dbh:release()
if not row then return end

local enabled = (row.estado == "activo") and "true" or "false"
local quota = tonumber(row.cuota_seg) or 600

XML_STRING = string.format([[<document type="freeswitch/xml">
  <section name="directory">
    <domain name="%s">
      <params>
        <param name="dial-string" value="error/user_not_registered"/>
      </params>
      <variables>
        <variable name="user_context" value="public"/>
      </variables>
      <groups>
        <group name="ims">
          <users>
            <user id="%s" cacheable="60000">
              <params>
                <param name="vm-enabled" value="%s"/>
                <param name="vm-skip-instructions" value="true"/>
                <param name="vm-disk-quota" value="%d"/>
              </params>
            </user>
          </users>
        </group>
      </groups>
    </domain>
  </section>
</document>]], dom, user, enabled, quota)
