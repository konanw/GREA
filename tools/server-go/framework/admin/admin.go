// Package admin is the operator's side of a game server: look a player up,
// make up for something lost, announce, disconnect, ban, and read the ledger.
//
// It is the subcommand `admin` of every game binary and runs as a process of
// its own beside the server, with the server's configuration: whoever can
// read that can use it, and there is no port or page to protect. Commands go
// through the same command pipeline as those of players, so the server keeps
// running; what has to reach connected players goes through the outbox, which
// the server delivers within a second.
//
// Every command that changes something is written to grea_admin_log.
package admin

import (
	"context"
	"errors"
	"flag"
	"fmt"
	"io"
	"os"
	"os/user"
	"slices"
	"strings"
	"time"

	"google.golang.org/protobuf/proto"

	"github.com/konanw/GREA/tools/server-go/framework/command"
	"github.com/konanw/GREA/tools/server-go/framework/config"
	"github.com/konanw/GREA/tools/server-go/framework/kernel"
	"github.com/konanw/GREA/tools/server-go/framework/store"
)

// Item is a number of one asset.
type Item struct {
	command.Asset
	Count int64
}

// Granter is implemented by modules whose players an administrator can give
// something.
type Granter interface {
	// Grantable describes an asset: how people call it and how many one grant
	// may give without --over. False: there is no such asset.
	Grantable(a command.Asset) (name string, most int64, ok bool)
	// GrantCommand builds the system command that gives the items to one
	// player. Its kind must be revision-free and refuse callers that are not
	// command.Context.System. request is the administrator's id of the grant,
	// the same when it is repeated.
	GrantCommand(request string, items []Item) (kind string, payload proto.Message, err error)
}

// Fact is one line about a player.
type Fact struct{ Name, Value string }

// Describer is implemented by modules that say more about a player than the
// balances of command.Balancer.
type Describer[S any] interface {
	Describe(state S) []Fact
}

// Noticer is implemented by modules whose client expects announcements in a
// form of its own. Otherwise they are a google.protobuf.StringValue under the
// topic NoticeTopic.
type Noticer interface {
	Notice(text string) (topic string, payload proto.Message, err error)
}

// NoticeTopic is the default topic of announcements.
const NoticeTopic = "notice"

// Game is what a command needs to know of the server it works on.
type Game[S any] struct {
	Config *config.Config
	Module command.Module[S]
	// Sets are the migrations of the login and game owners, to refuse a
	// database of another release.
	Sets map[kernel.Owner][]store.Set
}

// Opener reads the configuration file; data is the data directory of a local
// profile ("" otherwise).
type Opener[S any] func(file, data string) (Game[S], error)

type tool[S any] struct {
	Game[S]
	open  Opener[S]
	game  *store.DB
	login *store.DB
	clock kernel.Clock
	out   io.Writer

	file, data, by, zoneName string
	zone                     *time.Location
	yes                      bool
}

type spec[S any] struct {
	name, args, text string
	changes          bool
	run              func(t *tool[S], ctx context.Context, fs *flag.FlagSet, args []string) error
}

func specs[S any]() []spec[S] {
	return []spec[S]{
		{"find", "玩家", "账号、概况、货币和道具、有没有封禁", false, (*tool[S]).find},
		{"grant", "玩家|all --id 编号 --items 种类/编号:数量,... --note 原因", "补发。同一个 --id 对一个玩家只算一次，断了就用原来的编号再来一遍", true, (*tool[S]).grant},
		{"notice", "文字", "给现在在线的人发一条公告", true, (*tool[S]).notice},
		{"kick", "玩家 --reason 原因", "请下线并退出登录。他可以马上再登录", true, (*tool[S]).kick},
		{"ban", "玩家 --days 天数|--forever --reason 原因", "封禁账号并请下线。原因会告诉他", true, (*tool[S]).ban},
		{"unban", "玩家 --reason 原因", "解除封禁", true, (*tool[S]).unban},
		{"bans", "", "现在封着的账号", false, (*tool[S]).bans},
		{"log", "[玩家]", "管理命令的操作记录", false, (*tool[S]).log},
		{"ledger", "[玩家]", "流水：货币和道具为什么增减、剩多少", false, (*tool[S]).ledger},
		{"audit", "[玩家]", "拿流水和存档对账，有对不上的就算失败", false, (*tool[S]).audit},
		{"export", "--day 日期", "打印一天的全部流水，一行一个 JSON", false, (*tool[S]).export},
		{"progress", "--step 种类/编号", "打印每个玩家多久到哪一步，只有数字，没有名字、账号、编号和日期。给 grea server calibrate 用", false, (*tool[S]).progress},
	}
}

// Usage prints the commands.
func Usage(out io.Writer) {
	fmt.Fprintln(out, "管理命令，在服务器本机运行：")
	for _, s := range specs[struct{}]() {
		fmt.Fprintf(out, "  %s\n      %s\n", strings.TrimSpace(s.name+" "+s.args), s.text)
	}
	fmt.Fprintln(out, `
玩家写 32 位编号、账号，或者账号密码登录用的名字。
改东西的命令先说明要做什么，加 --yes 才做；每一次都留操作记录，--by 写是谁做的。
命令后面加 -h 看它的全部选项。`)
}

// Run executes one administrator command.
func Run[S any](ctx context.Context, args []string, open Opener[S], out, errOut io.Writer) error {
	if len(args) == 0 || slices.Contains([]string{"help", "-h", "-help", "--help"}, args[0]) {
		Usage(out)
		return nil
	}
	all := specs[S]()
	at := slices.IndexFunc(all, func(s spec[S]) bool { return s.name == args[0] })
	if at < 0 {
		return fmt.Errorf("没有管理命令 %s，用 admin help 看有哪些", args[0])
	}
	s, t := all[at], &tool[S]{open: open, clock: kernel.SystemClock, out: out}
	defer t.close()
	fs := flag.NewFlagSet(s.name, flag.ContinueOnError)
	fs.SetOutput(errOut)
	fs.Usage = func() {
		fmt.Fprintf(errOut, "admin %s\n%s\n", strings.TrimSpace(s.name+" "+s.args), s.text)
		fs.PrintDefaults()
	}
	fs.StringVar(&t.file, "config", "", "服务器的配置文件")
	fs.StringVar(&t.data, "data", "", "本地形态的数据目录")
	fs.StringVar(&t.zoneName, "zone", "", "日期和时刻按哪个时区，例如 +08:00；不写就用这台机器的")
	fs.StringVar(&t.by, "by", operator(), "谁在做，写进操作记录")
	if s.changes {
		fs.BoolVar(&t.yes, "yes", false, "真的做；不写就只说明要做什么")
	}
	err := s.run(t, ctx, fs, args[1:])
	if errors.Is(err, flag.ErrHelp) {
		return nil
	}
	return err
}

// start reads the words and options of a command, in any order, and opens the databases.
func (t *tool[S]) start(ctx context.Context, fs *flag.FlagSet, args []string, least, most int) ([]string, error) {
	var words []string
	for {
		if err := fs.Parse(args); err != nil {
			return nil, err
		}
		if fs.NArg() == 0 {
			break
		}
		words, args = append(words, fs.Arg(0)), fs.Args()[1:]
	}
	if len(words) < least || len(words) > most {
		fs.Usage()
		return nil, errors.New("用法不对")
	}
	var err error
	if t.zone, err = zone(t.zoneName); err != nil {
		return nil, err
	}
	if t.by = strings.TrimSpace(t.by); len(t.by) > 64 {
		return nil, errors.New("--by 太长")
	}
	if t.Game, err = t.open(t.file, t.data); err != nil {
		return nil, err
	}
	if s := t.Config.Storage; s.Driver == "sqlite" {
		if _, err := os.Stat(t.Config.File(s.SQLite.Path)); err != nil {
			return nil, fmt.Errorf("没有存档：%w", err) // opening would create an empty one
		}
	}
	for owner, db := range map[kernel.Owner]**store.DB{kernel.LoginData: &t.login, kernel.GameData: &t.game} {
		if *db, err = store.Open(ctx, t.Config, owner); err != nil {
			return nil, err
		}
		if err = store.Check(ctx, *db, t.Sets[owner]...); err != nil {
			return nil, err
		}
	}
	return words, nil
}

func (t *tool[S]) close() {
	for _, db := range []*store.DB{t.login, t.game} {
		if db != nil {
			_ = db.Close()
		}
	}
}

func (t *tool[S]) say(format string, args ...any) { fmt.Fprintf(t.out, format+"\n", args...) }

func (t *tool[S]) at(v time.Time) string { return v.In(t.zone).Format("2006-01-02 15:04:05") }

func zone(name string) (*time.Location, error) {
	if name == "" {
		return time.Local, nil
	}
	if v, err := time.Parse("-07:00", name); err == nil {
		_, offset := v.Zone()
		return time.FixedZone(name, offset), nil
	}
	z, err := time.LoadLocation(name)
	if err != nil {
		return nil, fmt.Errorf("--zone 写成 +08:00 这样，现在是 %s", name)
	}
	return z, nil
}

// operator is who runs the command when --by does not say.
func operator() string {
	for _, name := range []string{"SUDO_USER", "USER", "USERNAME"} {
		if v := os.Getenv(name); v != "" {
			return v
		}
	}
	if u, err := user.Current(); err == nil {
		return u.Username
	}
	return "unknown"
}
