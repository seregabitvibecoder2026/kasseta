{
  description = "Kasseta: sandboxed local music player for NixOS + KDE Plasma 6";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";

  outputs = { self, nixpkgs }:
    let
      systems = [ "x86_64-linux" "aarch64-linux" ];
      forAll = f: nixpkgs.lib.genAttrs systems (system: f nixpkgs.legacyPackages.${system});
    in
    {
      packages = forAll (pkgs: { default = import ./default.nix { inherit pkgs; }; });
      nixosModules.default = import ./module.nix;
    };
}
