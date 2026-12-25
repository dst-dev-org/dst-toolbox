#!/bin/bash
# Single-file installer. macOS provides Perl, bsdtar and curl. No Python or Homebrew.
set -eu
export PATH=/usr/bin:/bin:/usr/sbin:/sbin
unset PERL5LIB PERLLIB PERL5OPT PERL_UNICODE PERLIO PERL5DB CDPATH
exec /usr/bin/perl -f - "$@" <<'PERL'
use strict;
use warnings;
use JSON::PP;
use Digest::SHA qw(sha256_hex);
use File::Basename qw(dirname basename);
use File::Path qw(make_path);
use File::Copy qw(copy);
use File::Temp qw(tempfile);
use Fcntl qw(:flock);
use Getopt::Long qw(GetOptions :config no_auto_abbrev no_ignore_case);
use Encode qw(decode_utf8);
use POSIX ();

umask 0077;
binmode STDOUT, ':raw';
my $home = $ENV{HOME} // '';
$home =~ s{(?<=[^/])/$}{};
my ($root, $source, $pin, $no_path, $help, $recovery, $detail);
my @warnings;
my $max_archive = 128 * 1024 * 1024;
my $action = @ARGV && $ARGV[0] !~ /^-/ ? shift : 'install';
my $sha = qr/[a-f0-9]{64}/;
my $version = qr/(?:0|[1-9][0-9]{0,7})(?:\.(?:0|[1-9][0-9]{0,7})){2}/;

sub fail {
    $detail = $_[1] if defined $_[1];
    die "$_[0]\n";
}
sub exists_path { return -e $_[0] || -l $_[0] }
sub read_file {
    open my $fh, '<:raw', $_[0] or fail('read_failed');
    local $/;
    return scalar(<$fh>) // '';
}
sub write_file {
    my ($path, $data) = @_;
    open my $fh, '>:raw', $path or fail('write_failed');
    print {$fh} $data or fail('write_failed');
    close $fh or fail('write_failed');
}
sub digest {
    open my $fh, '<:raw', $_[0] or fail('read_failed');
    return Digest::SHA->new(256)->addfile($fh)->hexdigest;
}
sub capture {
    my ($code, @cmd) = @_;
    my $pid = open my $fh, '-|';
    defined $pid or fail($code);
    if (!$pid) {
        setpgrp(0, 0) or POSIX::_exit(126);
        exec {$cmd[0]} @cmd or POSIX::_exit(127);
    }
    binmode $fh, ':raw';
    my $stop = sub { alarm 0; kill 'KILL', -$pid, $pid; fail($code) };
    local $SIG{ALRM} = $stop;
    my $out = '';
    alarm 180;
    while (1) {
        my $n = sysread $fh, my $chunk, 65536;
        $stop->() unless defined $n;
        last unless $n;
        $out .= $chunk;
        $stop->() if length($out) > 4 * 1024 * 1024;
    }
    my $ok = close $fh;
    alarm 0;
    $ok or fail($code);
    return $out;
}
sub object {
    my ($raw, $error) = @_;
    my $v = eval { decode_json($raw) };
    ref($v) eq 'HASH' or fail($error);
    return $v;
}
sub names {
    opendir my $dh, $_[0] or fail('read_failed');
    return sort grep { $_ ne '.' && $_ ne '..' } readdir $dh;
}
sub safe_path {
    my ($path) = @_;
    $path =~ m{^/[^/]} && $path !~ m{(?:^|/)\.{1,2}(?:/|$)|//|/$|[\x00-\x1f:]} or fail('invalid_path');
    for (my $dir = $path; $dir ne '/'; $dir = dirname($dir)) {
        next unless -l $dir;
        ($dir eq '/var' || $dir eq '/tmp') && (lstat $dir)[4] == 0 &&
            readlink($dir) eq "private$dir" or fail('linked_path');
    }
}

sub fetch_package {
    my ($archive) = @_;
    my $remote = $source =~ m{^https://}i;
    $source !~ m{^[a-z][a-z0-9+.-]*://}i || $remote or fail('https_required');
    if (!$remote) {
        -f $source or fail('package_missing');
        -s $source <= $max_archive or fail('package_too_large');
        if (!defined $pin) {
            my $sums = dirname($source).'/SHA256SUMS';
            -f $sums or fail('checksum_required');
            my $name = basename($source);
            my $data = read_file($sums);
            $data =~ s/^\xef\xbb\xbf//;
            my @hits = $data =~ /^([a-fA-F0-9]{64}) [ *]\Q$name\E\r?$/mg;
            @hits == 1 or fail('checksum_required');
            $pin = $hits[0];
        }
    }
    defined($pin) && lc($pin) =~ /\A$sha\z/ or fail('checksum_required');
    $pin = lc $pin;
    if ($remote) {
        system('/usr/bin/curl', '-q', '-fsSL', '--proto', '=https', '--proto-redir', '=https',
               '--max-filesize', $max_archive,
               '--connect-timeout', '20', '--max-time', '300', '--output', $archive, '--', $source)
            == 0 or fail('download_failed');
    } else {
        copy($source, $archive) or fail('copy_failed');
    }
    -s $archive <= $max_archive or fail('package_too_large');
    digest($archive) eq $pin or fail('checksum_mismatch');
}

# bsdtar rejects traversal through symlinks. Only the wheel's documented
# relative aliases may be present, and no archive entry may be below one.
sub extract {
    my ($archive, $work) = @_;
    my (%seen, %links, $folder);
    local $ENV{LC_ALL} = 'C';
    my $total = 0;
    my @list = split /\n/, capture('invalid_archive', '/usr/bin/tar', '-tzf', $archive);
    @list <= 4096 or fail('invalid_archive');
    my @details = split /\n/, capture('invalid_archive', '/usr/bin/tar', '--numeric-owner', '-tvzf', $archive);
    @list && @list == @details or fail('invalid_archive');
    for my $name (@list) {
        my $line = shift @details;
        my ($top) = $name =~ m{\A(dst-toolbox-$version-macos-arm64)/};
        $folder //= $top;
        my ($size) = $line =~ /^[-dl]\S*\s+\d+\s+\d+\s+\d+\s+(\d+)\s/;
        defined($size) && ($total += $size) <= 512 * 1024 * 1024 or fail('invalid_archive');
        my $key = lc $name;
        $key =~ s{/$}{};
        defined($top) && $folder eq $top &&
            $name =~ m{\A[\w./+@-]+\z} && $name !~ m{/\.\.?/|/\.\.?\z|//} &&
            !$seen{$key}++ or fail('invalid_archive');
        if ($line =~ /^l/) {
            my ($lib) = $name =~ m{^\Q$folder\E/_internal/([\w.+-]+\.dylib)$};
            defined($lib) && $line =~ m{ \Q$name\E -> PIL/\.dylibs/\Q$lib\E\z} or fail('invalid_archive');
            $links{lc $name} = 1;
        }
    }
    for my $name (keys %seen) {
        for my $link (keys %links) {
            index($name, "$link/") != 0 or fail('invalid_archive');
        }
    }
    system('/usr/bin/tar', '-xzf', $archive, '--no-same-owner', '--no-same-permissions',
           '--no-fflags', '--no-xattrs', '--no-mac-metadata', '-C', $work) == 0 or fail('invalid_archive');
    return "$work/$folder";
}

# Compare the actual inventory, including empty folders and aliases. Uninstall
# must never recursively discard a user's untracked file.
sub inspect {
    my ($dir, $installed) = @_;
    my $bad = $installed ? 'modified_install' : 'invalid_archive';
    my $path = "$dir/manifest.json";
    -d $dir && !-l $dir && -f $path && !-l $path or fail($bad);
    my $raw = read_file($path);
    my $m = object($raw, $bad);
    my $v = $m->{cli_version} // '';
    $v =~ /\A$version\z/ && ($m->{platform} // '') eq 'macos-arm64' &&
        ($m->{channel} // '') =~ /\A(?:local-preview|release)\z/ &&
        ref($m->{files}) eq 'HASH' && ref($m->{links}) eq 'HASH' or fail($bad);
    my %files = %{$m->{files}};
    my %links = %{$m->{links}};
    $files{'manifest.json'} = sha256_hex($raw);
    if ($installed) {
        $files{'.dst-manifest'} = sha256_hex(sha256_hex($raw));
    } else {
        basename($dir) eq "dst-toolbox-$v-macos-arm64" or fail($bad);
        !exists($files{'.dst-manifest'}) or fail($bad);
    }
    my %folders;
    for my $item (keys %files, keys %links) {
        $item =~ m{\A[\w.+@-]+(?:/[\w.+@-]+)*\z} && $item !~ m{(^|/)\.\.?(/|$)} or fail($bad);
        for (my $d = dirname($item); $d ne '.'; $d = dirname($d)) { $folders{$d} = 1 }
    }
    for my $bin (qw(dst-toolbox backend/ktech backend/krane backend/klei-scml-stage backend/fullmoon-dst)) {
        exists $files{$bin} && -x "$dir/$bin" or fail($bad);
    }
    exists $files{'licenses/components.json'} or fail($bad);
    my @pending = ('');
    while (@pending) {
        my $prefix = pop @pending;
        for my $leaf (names("$dir/$prefix")) {
            my $name = "$prefix$leaf";
            my $file = "$dir/$name";
            if (-l $file) {
                my $target = delete $links{$name};
                defined($target) && $name eq "_internal/$leaf" && $leaf =~ /\.dylib\z/ &&
                    $target eq "PIL/.dylibs/$leaf" && readlink($file) eq $target &&
                    -f $file or fail($bad);
            } elsif (-d $file) {
                delete $folders{$name} or fail($bad, $name);
                push @pending, "$name/";
            } else {
                my $expected = delete $files{$name};
                defined($expected) && -f $file && (stat($file))[3] == 1 &&
                    digest($file) eq $expected or fail($bad, $name);
            }
        }
    }
    !%files && !%links && !%folders or fail($bad);
    write_file("$dir/.dst-manifest", sha256_hex($raw)) unless $installed;
    return $v;
}

sub probe {
    my ($app, $v) = @_;
    for my $cmd (qw(capabilities doctor selftest)) {
        my $error = $cmd.'_failed';
        my $line = capture($error, "$app/dst-toolbox", '--json', $cmd);
        $line =~ /\A[^\r\n]+\r?\n?\z/ or fail($error);
        my $r = object($line, $error);
        my $d = $r->{data};
        ref($d) eq 'HASH' && JSON::PP::is_bool($r->{passed}) && $r->{passed} &&
            $r->{command} eq $cmd && $r->{cli_version} eq $v && $r->{report_version} == 1 &&
            $r->{code} eq 'ok' or fail($error);
        if ($cmd eq 'doctor') {
            $d->{system} eq 'Darwin' && $d->{machine} eq 'arm64' && $d->{available} or fail($error);
        } else {
            my $set = $cmd eq 'capabilities' ? $d->{actions} : $d->{checks};
            ref($set) eq 'ARRAY' or fail($error);
            my %have = map { $_ => 1 } @$set;
            my @required = $cmd eq 'capabilities'
                ? qw(doctor selftest assets.audit assets.anim.pack assets.anim.unpack)
                : qw(texture dxt5 lua local_atlas local-demo-roundtrip local-rig-roundtrip replace render);
            $have{$_} or fail($error) for @required;
        }
    }
}

# Keep user dotfiles byte-for-byte outside our one marked export.
sub profile_change {
    my ($record, $remove) = @_;
    return if !$remove && $no_path;
    return if $remove && !$record->{profile};
    safe_path($home);
    my $name = '.zprofile';
    if ($remove) {
        $name = $record->{profile};
    } elsif (($ENV{SHELL} // '') =~ m{/bash$}) {
        ($name) = grep { -e "$home/$_" } qw(.bash_profile .bash_login .profile);
        $name //= '.bash_profile';
    } elsif (($ENV{SHELL} // '') !~ m{/zsh$}) {
        push @warnings, 'path_not_registered';
        return;
    }
    $name =~ /^\.(?:zprofile|bash_profile|bash_login|profile)\z/ or fail('profile_changed');
    my $profile = "$home/$name";
    safe_path($profile);
    my $exists = -e $profile;
    !$exists || (-f $profile && (stat($profile))[3] == 1) or fail('profile_changed');
    my $writable = sub {
        return unless $exists;
        my @info = lstat($profile);
        -f _ && $info[3] == 1 && $info[4] == $> && ($info[2] & 0200) &&
            -w $profile or fail('profile_read_only');
    };
    my $old = $exists ? read_file($profile) : '';
    my $quoted = $root;
    $quoted =~ s/'/'\\''/g;
    my $line = "export PATH='$quoted/current':\"\$PATH\" # dst-toolbox managed";
    my $new = $old;
    if ($remove) {
        return unless $exists && $new =~ s/^\Q$line\E\r?(?:\n|\z)//m;
        chop $new if $record->{separator} && sha256_hex($new) eq $record->{before};
    } else {
        return if $old =~ /^\Q$line\E\r?$/m;
        $record->{profile} = $name;
        $record->{created} = $exists ? 0 : 1;
        $record->{separator} = length($old) && $old !~ /\n\z/ ? 1 : 0;
        $new .= "\n" if $record->{separator};
        $record->{before} = sha256_hex($new);
        $new .= "$line\n";
    }
    $writable->();
    return sub {
        $writable->();
        !-l $profile && ($exists ? (-f $profile && read_file($profile) eq $old) : !-e $profile)
            or fail('profile_changed');
        if ($remove && $record->{created} && !length($new)) {
            unlink $profile or fail('profile_write_failed');
        } else {
            my ($fh, $temp) = eval { tempfile('.dst-profile-XXXXXXXX', DIR => $home, UNLINK => 1) };
            $fh or fail('profile_write_failed');
            print {$fh} $new or fail('profile_write_failed');
            close $fh or fail('profile_write_failed');
            if ($exists) { chmod((stat($profile))[2] & 0777, $temp) or fail('profile_write_failed') }
            rename $temp, $profile or fail('profile_write_failed');
        }
    };
}

# Publish the intent before adding a slot. The atomic current rename is the
# commit point. No directory is chosen for removal by age or version number.
sub begin_switch {
    my ($work, $from, $previous, $to, $candidate) = @_;
    my $intent = {
        receipt => digest("$root/install.json"), from => $from, previous => $previous, to => $to,
        incoming => digest("$candidate/manifest.json"),
        retiring => $previous ? digest("$root/releases/$previous/manifest.json") : undef,
    };
    my $contents = encode_json($intent);
    write_file("$work/intent", $contents);
    !exists_path("$root/.switch.json") && rename("$work/intent", "$root/.switch.json")
        or fail('write_failed');
    return $contents;
}

sub interrupted_switch {
    my ($active, $versions) = @_;
    my $marker = "$root/.switch.json";
    my $bad = 'recovery_required';
    $recovery = $root;
    -f $marker && !-l $marker && (stat $marker)[3] == 1 or fail($bad);
    my $txn = object(read_file($marker), $bad);
    my ($from, $old, $to) = @$txn{qw(from previous to)};
    my %allowed;
    for my $slot ($from, $to, (defined $old ? $old : ())) {
        defined($slot) && $slot =~ /\A$sha\z/ && !$allowed{$slot}++ or fail($bad);
    }
    ($txn->{receipt} // '') eq digest("$root/install.json") && exists($versions->{$from})
        && ($active eq $from || $active eq $to) or fail($bad);
    $allowed{$_} or fail($bad) for keys %$versions;
    my $committed = $active eq $to;
    my $previous = $committed ? $from : $old;
    my $extra = $committed ? $old : $to;
    !defined($previous) || exists($versions->{$previous}) or fail($bad);
    for my $pair ([$old, 'retiring'], [$to, 'incoming']) {
        my ($slot, $field) = @$pair;
        next unless defined($slot) && exists $versions->{$slot};
        digest("$root/releases/$slot/manifest.json") eq ($txn->{$field} // '') or fail($bad);
    }
    if ($action eq 'status') {
        push @warnings, 'interrupted_update';
    } else {
        if (defined($extra) && exists $versions->{$extra}) {
            my $temp = staging(dirname($root));
            my $path = "$root/releases/$extra";
            $temp->unlink_on_destroy(0);
            rename $path, "$temp/retired" or fail($bad);
            $recovery = "$temp";
            if (!eval { inspect("$temp/retired", 1); 1 }) {
                my $error = $@;
                !exists_path($path) && rename("$temp/retired", $path) or fail('restore_failed');
                $temp->unlink_on_destroy(1);
                $recovery = $root;
                die $error;
            }
            $temp->unlink_on_destroy(1);
            $recovery = $root;
            delete $versions->{$extra};
        }
        unlink $marker or fail($bad);
        push @warnings, 'recovered_update';
    }
    $recovery = undef;
    return $previous;
}

sub state {
    my ($base) = @_;
    my $bad = 'unmanaged_root';
    -d $base && !-l $base or fail($bad);
    my $pending = exists_path("$base/.switch.json");
    for my $leaf (names($base)) {
        $leaf =~ /\A(?:current|install\.json|releases|\.switch\.json)\z/ or fail($bad, $leaf);
    }
    -l "$base/current" && -d "$base/releases" && !-l "$base/releases" &&
        -f "$base/install.json" && !-l "$base/install.json" or fail($bad);
    my $record = object(read_file("$base/install.json"), $bad);
    ($record->{owner} // '') eq 'dst-toolbox/macos/v1' &&
        ($record->{location} // '') eq sha256_hex($root) or fail($bad);
    my ($active) = readlink("$base/current") =~ m{\Areleases/($sha)\z};
    my @slots = names("$base/releases");
    $active && @slots <= 3 && grep($_ eq $active, @slots) or fail($bad);
    my %versions;
    for my $slot (@slots) {
        $slot =~ /\A$sha\z/ or fail($bad);
        $versions{$slot} = inspect("$base/releases/$slot", 1);
    }
    my ($previous) = grep { $_ ne $active } @slots;
    if ($pending) {
        $base eq $root or fail($bad);
        $previous = interrupted_switch($active, \%versions);
    } elsif (@slots > 2) {
        $recovery = $base;
        fail('recovery_required');
    }
    return ($record, $active, $previous, \%versions);
}

sub lower_version {
    my ($new, $old) = @_;
    my @a = split /\./, $new;
    my @b = split /\./, $old;
    for (0..2) { return $a[$_] < $b[$_] if $a[$_] != $b[$_] }
    return 0;
}

sub staging {
    my ($parent) = @_;
    return eval { File::Temp->newdir('.dst-stage-XXXXXXXX', DIR => $parent) }
        || fail('unwritable_root');
}

sub run {
    my $needs = $action eq 'install' || $action eq 'update';
    $action =~ /\A(?:install|update|rollback|uninstall|status)\z/ &&
        ($needs ? (defined $source && length($source)) : (!defined $source && !defined $pin))
        or fail('invalid_arguments');
    capture('unsupported_platform', '/usr/bin/uname', '-sm') eq "Darwin arm64\n"
        or fail('unsupported_platform');
    safe_path($root);
    my $parent = dirname($root);
    if (!-d $parent) {
        return {changed => JSON::PP::false} if $action eq 'uninstall';
        $action eq 'install' or fail('not_installed');
        eval { make_path($parent, {mode => 0700}); 1 } or fail('unwritable_root');
    }
    open my $lock, '<', $parent or fail('unwritable_root');
    flock($lock, LOCK_EX|LOCK_NB) or fail('install_busy');
    safe_path($root);
    my $installed = exists_path($root);
    if (!$installed && $action eq 'uninstall') { return { changed => JSON::PP::false } }
    $installed || $action eq 'install' or fail('not_installed');
    my ($record, $active, $previous, $versions);
    my $register;
    if ($installed) {
        ($record, $active, $previous, $versions) = state($root);
        if ($action eq 'status') {
            return {version => $versions->{$active}, sha256 => $active,
                    previous => ($previous ? $versions->{$previous} : undef)};
        }
    } else {
        $record = {owner => 'dst-toolbox/macos/v1', location => sha256_hex($root)};
        $register = profile_change($record, 0);
    }
    my $work = staging($parent);
    # Never auto-clean the only copy of an existing installation on restore failure.
    my $protect = sub {
        $work->unlink_on_destroy(!$_[0]);
        $recovery = $_[0] ? "$work" : undef;
    };
    if ($action eq 'uninstall') {
        $no_path && $record->{profile} and fail('path_registered');
        my $change = profile_change($record, 1);
        $protect->(1);
        if (!rename $root, "$work/removed") {
            $protect->(0);
            fail('remove_failed');
        }
        if (!eval { state("$work/removed"); $change->() if $change; 1 }) {
            my $error = $@;
            !exists_path($root) && rename("$work/removed", $root) or fail('restore_failed');
            $protect->(0);
            die $error;
        }
        $protect->(0);
        return {changed => JSON::PP::true};
    }

    my ($candidate, $v);
    if ($needs) {
        my $archive = "$work/package.tar.gz";
        fetch_package($archive);
        if ($installed && $pin eq $active) {
            return {version => $versions->{$active}, sha256 => $pin, changed => JSON::PP::false};
        }
        !$installed || $action eq 'update' or fail('use_update');
        $candidate = extract($archive, $work);
        $v = inspect($candidate, 0);
        $installed && lower_version($v, $versions->{$active}) and fail('downgrade');
    } else {
        $previous or fail('no_previous');
        $pin = $previous;
        $v = $versions->{$pin};
        $candidate = "$root/releases/$pin";
    }
    probe($candidate, $v);
    inspect($candidate, 1);
    if (!$installed) {
        my $new = "$work/new";
        mkdir($new) && mkdir("$new/releases") or fail('write_failed');
        write_file("$new/install.json", encode_json($record));
        rename $candidate, "$new/releases/$pin" or fail('write_failed');
        symlink "releases/$pin", "$new/current" or fail('write_failed');
        !exists_path($root) && rename($new, $root) or fail('install_failed');
        if ($register && !eval { $register->(); 1 }) {
            my $error = $@;
            $recovery = $root;
            rename $root, "$work/aborted" or fail('restore_failed');
            $protect->(1);
            state("$work/aborted");
            $protect->(0);
            die $error;
        }
    } else {
        # Download and smoke checks may have taken minutes. Recheck before the swap.
        my (undef, $now, $old) = state($root);
        $now eq $active && ($old // '') eq ($previous // '') or fail('modified_install');
        # A single same-volume rename changes the executable used by new callers.
        my $fresh = !$previous || $pin ne $previous;
        symlink "releases/$pin", "$work/current" or fail('write_failed');
        if ($fresh) {
            my $intent = begin_switch($work, $active, $previous, $pin, $candidate);
            if (!rename $candidate, "$root/releases/$pin") {
                my $marker = "$root/.switch.json";
                $recovery = $root unless eval {
                    -f $marker && !-l $marker && read_file($marker) eq $intent && unlink $marker
                };
                fail('write_failed');
            }
        }
        # The candidate may already have been visible to another caller. Never
        # let automatic cleanup remove files added during a failed activation.
        my $withdraw = sub {
            $protect->(1);
            rename "$root/releases/$pin", $candidate or fail('restore_failed');
            unlink "$root/.switch.json" or fail('restore_failed');
            inspect($candidate, 1);
            $protect->(0);
        };
        if (!rename "$work/current", "$root/current") {
            $withdraw->() if $fresh;
            fail('switch_failed');
        }
        if ($fresh && $previous) {
            $protect->(1);
            my $old_dir = "$root/releases/$previous";
            my $moved = rename $old_dir, "$work/retired";
            if (!$moved || !eval { inspect("$work/retired", 1); 1 }) {
                my $error = $moved ? $@ : "retire_failed\n";
                symlink("releases/$active", "$work/restore") && rename("$work/restore", "$root/current")
                    or fail('restore_failed');
                if ($moved) {
                    !exists_path($old_dir) && rename("$work/retired", $old_dir) or fail('restore_failed');
                }
                $withdraw->();
                die $error;
            }
            $protect->(0);
        }
        if ($fresh && !unlink "$root/.switch.json") { push @warnings, 'cleanup_pending' }
    }
    return {version => $v, sha256 => $pin, changed => JSON::PP::true};
}

my $result = eval {
    {
        local $SIG{__WARN__} = sub { fail('invalid_arguments') };
        GetOptions('package=s' => \$source, 'sha256=s' => \$pin, 'root=s' => \$root,
                   'no-path' => \$no_path, 'help' => \$help) && !@ARGV or fail('invalid_arguments');
    }
    if ($help) {
        print "bash install.sh [install|update|rollback|status|uninstall] [--package FILE_OR_HTTPS] [--sha256 HEX] [--root ABS] [--no-path]\n";
        exit 0;
    }
    if (!defined $root) {
        safe_path($home);
        $root = "$home/.local/share/dst-toolbox";
    }
    $root =~ s{(?<=[^/])/$}{};
    run();
};
my $code = $result ? 'ok' : ($@ =~ /\A([a-z_]+)\n\z/ ? $1 : 'install_failed');
my %extra = defined($recovery) ? (recovery => decode_utf8($recovery)) : ();
$extra{warnings} = \@warnings if @warnings;
$extra{detail} = decode_utf8($detail) if defined $detail;
print encode_json({ action => decode_utf8($action), code => $code, root => decode_utf8($root // ''), %extra,
                    passed => $result ? JSON::PP::true : JSON::PP::false, %{$result // {}} }), "\n";
exit($result ? 0 : 2);
PERL
