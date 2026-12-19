self:
{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.programs.ota-install;
  base = self.packages.${pkgs.stdenv.hostPlatform.system}.default;
  wrapped = pkgs.writeShellApplication {
    name = "ota-install";
    text = ''
      ${lib.optionalString (cfg.url != null) "export OTA_URL=${lib.escapeShellArg cfg.url}"}
      ${lib.optionalString (
        cfg.accessCommand != null
      ) "export OTA_ACCESS_COMMAND=${lib.escapeShellArg cfg.accessCommand}"}
      exec ${lib.getExe base} "$@"
    '';
  };
in
{
  options.programs.ota-install = {
    enable = lib.mkEnableOption "the ota-install client for the cloud iOS install page";
    url = lib.mkOption {
      type = lib.types.nullOr lib.types.str;
      default = null;
      description = "Install page deployment; null uses the client's default.";
    };
    accessCommand = lib.mkOption {
      type = lib.types.nullOr lib.types.str;
      default = null;
      example = "my-secret-tool read ota-id && my-secret-tool read ota-secret";
      description = "Shell command printing this caller's Access service token client id and secret on two lines.";
    };
  };

  config = lib.mkIf cfg.enable { home.packages = [ wrapped ]; };
}
