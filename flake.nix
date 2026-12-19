{
  description = "iOS app template; exports the ota-install client for the cloud install page";
  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixpkgs-unstable";

  outputs =
    { self, nixpkgs }:
    {
      packages = nixpkgs.lib.genAttrs [ "aarch64-darwin" "x86_64-darwin" ] (
        system:
        let
          pkgs = nixpkgs.legacyPackages.${system};
        in
        {
          default = pkgs.writeShellApplication {
            name = "ota-install";
            runtimeInputs = [ pkgs.python3 ];
            text = ''
              umask 077
              exec python3 ${./scripts/ota-install.py} "$@"
            '';
          };
        }
      );
      homeModules.default = import ./nix/ota-install.nix self;
    };
}
