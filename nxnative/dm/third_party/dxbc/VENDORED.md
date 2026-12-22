# Why this is a copy and not a submodule

The submodule pointed at `github.com/PancakeTAS/dxbc` commit
`78ab59a8aaeb43cd1b0a5e91ba86722433a10b78`. That repository is no longer
available, so a clean clone could not build.

These files come from `github.com/ducvd89/bloodframe` commit
`f4ac713aef58d9403a136e179b3b0d163d85eb66`, directory `thirdparty/dxbc`, which
states they are the same commit. 36 of the 54 source files are byte-identical
to files in the official DXVK history. The other 18 differ. The match to the
original commit cannot be proven without the original repository.

License: zlib/libpng, see `LICENSE.md`.
