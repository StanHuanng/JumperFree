# Host gcc, STM32 GNU tools, CMake, Ninja and Python 3.11+ on PATH.
param([string]$Python = 'python')
$ErrorActionPreference = 'Stop'
function Invoke-CheckedCommand {
    param([string]$Tool, [string[]]$Arguments)
    & $Tool @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$Tool failed ($LASTEXITCODE)" }
}
Push-Location $PSScriptRoot
try {
    New-Item -ItemType Directory -Force build | Out-Null
    $common = @('-std=c11','-Wall','-Wextra','-Werror','-I../../include')
    $core = @('../../src/jf2_protocol.c','../../src/jf2_state.c','../../src/jf2_crc.c')
    $native = $common + @('-O2','-D__USE_MINGW_ANSI_STDIO=1','-I../../host_test','../../host_test/memory_hw.c') + $core
    $board = @('-DJF2_MINI_REVC','supervisor.c','routing.c')
    foreach ($case in @('locked','simulation')) {
        $flags = $native + $board + @('test.c','-o',"build/$case.exe")
        if ($case -eq 'simulation') { $flags += '-DRC_HOST_SIM' }
        Write-Output $case
        Invoke-CheckedCommand gcc $flags
        Invoke-CheckedCommand "./build/$case.exe"
    }
    foreach ($case in @('v01','mini')) {
        $flags = $native + @('../../host_test/vector_runner.c','-o',"build/$case.exe")
        if ($case -eq 'mini') { $flags += @('-DJF2_PROFILE_MINI','../../host_test/core_tests_mini.c') }
        else { $flags += '../../host_test/core_tests.c' }
        Invoke-CheckedCommand gcc $flags
        Invoke-CheckedCommand "./build/$case.exe" @('--self-test')
        if ($case -eq 'v01') {
            $vectors = @(Get-ChildItem ../../../protocol/vectors/*.vec | ForEach-Object { $_.FullName })
            if (!$vectors.Count) { throw 'Missing vectors' }
            Invoke-CheckedCommand "./build/$case.exe" $vectors
        }
    }
    foreach ($case in @('safe','load')) {
        $flags = $common + $core + $board + @('-O2','-D__USE_MINGW_ANSI_STDIO=1',
            'controller.c','sense.c','diag.c','boot_light.c','integration.c','-o',"build/$case-test.exe")
        $load='OFF'
        if ($case -eq 'load') { $flags+='-DRC_LOAD_TRIAL'; $load='ON' }
        Invoke-CheckedCommand gcc $flags
        Invoke-CheckedCommand "./build/$case-test.exe"
        Invoke-CheckedCommand cmake @('-S','.','-B',"build/$case",'-G','Ninja',"-DRC_LOAD_TRIAL=$load")
        Invoke-CheckedCommand cmake @('--build',"build/$case",'-j','6')
    }
    Invoke-CheckedCommand $Python @('verify_image.py','build/safe/mini_revc','build/load/mini_revc_load_trial')
    Invoke-CheckedCommand './build/safe-test.exe' @('bench')
} finally {
    Pop-Location
}
