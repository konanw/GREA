package stack

import (
	"bytes"
	"context"
	"database/sql"
	"encoding/json"
	"log/slog"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"google.golang.org/protobuf/types/known/anypb"
	"google.golang.org/protobuf/types/known/wrapperspb"

	clientv1 "github.com/konanw/GREA/tools/server-go/framework/api/clientv1"
	v1 "github.com/konanw/GREA/tools/server-go/framework/api/serverv1"
	"github.com/konanw/GREA/tools/server-go/framework/config"
	"github.com/konanw/GREA/tools/server-go/framework/host"
	"github.com/konanw/GREA/tools/server-go/framework/kernel"
	"github.com/konanw/GREA/tools/server-go/framework/testkit"
)

const adminCredential = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"

type adminStack struct {
	t    *testing.T
	dir  string
	base string
	stop func()
}

func purseGame(*config.Config) (Game[*testkit.PurseState], error) {
	return Game[*testkit.PurseState]{Module: testkit.Purse{Game: "sample"}}, nil
}

func startAdmin(t *testing.T) *adminStack {
	t.Helper()
	s := &adminStack{t: t, dir: filepath.Join(t.TempDir(), "服务器 一")} // names people use
	if err := os.MkdirAll(s.dir, 0o700); err != nil {
		t.Fatal(err)
	}
	c := localConfig(t, s.dir)
	raw, _ := json.Marshal(c)
	if err := os.WriteFile(filepath.Join(s.dir, "server.json"), raw, 0o600); err != nil {
		t.Fatal(err)
	}
	g, _ := purseGame(c)
	ctx, cancel := context.WithCancel(context.Background())
	ready, done := make(chan host.Ready, 1), make(chan error, 1)
	go func() {
		done <- Run(ctx, c, g, Options{Log: slog.New(slog.NewTextHandler(os.Stderr, &slog.HandlerOptions{Level: slog.LevelWarn})),
			OnReady: func(r host.Ready) { ready <- r }})
	}()
	select {
	case r := <-ready:
		s.base = r.Facts["gateway.url"]
	case err := <-done:
		t.Fatalf("stack failed: %v", err)
	}
	s.stop = func() { cancel(); <-done }
	t.Cleanup(cancel)
	return s
}

// admin runs one command the way the binary does and returns what it printed.
func (s *adminStack) admin(code int, args ...string) string {
	s.t.Helper()
	var out, errOut bytes.Buffer
	args = append(append([]string{"admin"}, args...), "-config", filepath.Join(s.dir, "server.json"))
	if got := run(purseGame, args, &out, &errOut); got != code {
		s.t.Fatalf("%v: exit %d, expected %d\n%s%s", args, got, code, out.String(), errOut.String())
	}
	return out.String() + errOut.String()
}

func (s *adminStack) says(text string, words ...string) {
	s.t.Helper()
	for _, w := range words {
		if !strings.Contains(text, w) {
			s.t.Fatalf("expected %q in:\n%s", w, text)
		}
	}
}

func (s *adminStack) signIn(account string) (*testkit.Client, *clientv1.SignInReply, error) {
	c, in := testkit.NewClient(s.base), &clientv1.SignInReply{}
	err := c.Call(context.Background(), "SignIn", &clientv1.SignInRequest{Provider: "companion", Credential: adminCredential, Account: account}, in)
	c.Token = in.AccessToken
	return c, in, err
}

func (s *adminStack) play(c *testkit.Client, player, kind string, coins int64) (int64, error) {
	payload, _ := anypb.New(wrapperspb.Int64(coins))
	out, left := &v1.CommandResult{}, &wrapperspb.Int64Value{}
	if err := c.Call(context.Background(), "Execute", &clientv1.ExecuteRequest{PlayerId: player,
		Command: &v1.Command{OperationId: kernel.NewID(), Kind: kind, ConfigVersion: "v1", Payload: payload}}, out); err != nil {
		return 0, err
	}
	return left.Value, out.View.UnmarshalTo(left)
}

func (s *adminStack) newPlayer(account string) (*testkit.Client, string, string) {
	s.t.Helper()
	c, in, err := s.signIn(account)
	if err != nil {
		s.t.Fatal(err)
	}
	player := kernel.NewID()
	if _, err := s.play(c, player, "earn", 5); err != nil {
		s.t.Fatal(err)
	}
	return c, player, in.AccountId
}

func (s *adminStack) coins(player, expected string) {
	s.t.Helper()
	s.says(s.admin(0, "find", player), "金币（currency/coins）："+expected+"\n")
}

func TestAdminGrantsOnce(t *testing.T) {
	s := startAdmin(t)
	defer s.stop()
	_, one, account := s.newPlayer("一")
	_, two, _ := s.newPlayer("二")

	grant := []string{"grant", one, "--id", "fix-1", "--items", "currency/coins:100,item/lamp:2", "--note", "掉线补偿"}
	s.says(s.admin(0, grant...), "金币（currency/coins） × 100", "--yes")
	s.coins(one, "15") // nothing happened yet
	yes := append(grant, "--yes", "--by", "值班的人")
	s.says(s.admin(0, yes...), "已补发给 1 人")
	s.says(s.admin(0, yes...), "没有再给", "已补发给 0 人")
	s.coins(one, "115")

	// The receipt is deleted after some days; the log still knows.
	db, err := sql.Open("sqlite", filepath.Join(s.dir, "data", "game.sqlite3")+"?_pragma=busy_timeout(10000)")
	if err != nil {
		t.Fatal(err)
	}
	defer db.Close()
	if _, err := db.Exec(`DELETE FROM grea_receipts`); err != nil {
		t.Fatal(err)
	}
	s.admin(0, yes...)
	s.coins(one, "115")

	// The same id for something else, too much, unknown things and unknown players.
	for word, args := range map[string][]string{
		"已经用在别的补发上": {"grant", two, "--id", "fix-1", "--items", "currency/coins:50", "--note", "掉线补偿", "--yes"},
		"--over":    {"grant", one, "--id", "fix-2", "--items", "currency/coins:501", "--note", "x", "--yes"},
		"游戏里没有":     {"grant", one, "--id", "fix-2", "--items", "currency/gold:5", "--note", "x", "--yes"},
		"看不懂":       {"grant", one, "--id", "fix-2", "--items", "currency/coins:-5", "--note", "x", "--yes"},
		"--note":    {"grant", one, "--id", "fix-2", "--items", "currency/coins:5", "--yes"},
		"找不到玩家":     {"grant", kernel.NewID(), "--id", "fix-2", "--items", "currency/coins:5", "--note", "x", "--yes"},
		"没有管理命令":    {"give"},
		"用法不对":      {"find"},
	} {
		s.says(s.admin(1, args...), word)
	}
	// The game refuses, and the refusal is kept.
	s.says(s.admin(1, "grant", one, "--id", "fix-3", "--items", "currency/coins:900", "--note", "x", "--over", "--yes"), "FULL")
	s.coins(one, "115")

	// Everyone: the number of people is asked for, and a second run gives only to those who have nothing.
	all := []string{"grant", "all", "--id", "fix-1", "--items", "currency/coins:100,item/lamp:2", "--note", "掉线补偿", "--yes", "--by", "值班的人"}
	s.says(s.admin(1, all...), "人数 2")
	s.says(s.admin(0, append(all, "--count", "2")...), "有 1 人", "已补发给 1 人")
	s.coins(one, "115")
	s.coins(two, "115")

	s.says(s.admin(0, "log"), "2 人", "fix-1", "掉线补偿", "值班的人", "fix-3", "游戏没有接受")
	s.says(s.admin(0, "log", account), one)
	ledger := s.admin(0, "ledger", one)
	s.says(ledger, "+100  剩 115  gift  admin:fix-1", "一开始就有的", "earn  第 1 关")
	if strings.Count(ledger, "admin:fix-1") != 2 { // coins and lamps, once each
		t.Fatal(ledger)
	}
	s.says(s.admin(0, "ledger", "--asset", "item", "--limit", "1"), "还有更早的", "灯（item/lamp）")
	s.says(s.admin(0, "ledger", "--day", "2001-01-01"), "没有流水")
	s.says(s.admin(0, "audit"), "对了 2 人", "都对得上")

	today := time.Now().In(time.FixedZone("", 8*3600)).Format("2006-01-02")
	lines := strings.Split(strings.TrimSpace(s.admin(0, "export", "--day", today, "--zone", "+08:00")), "\n")
	var row struct {
		At, Player, Kind, Reason string
		Delta                    int64
		Balance                  *int64
	}
	if len(lines) != 8 || json.Unmarshal([]byte(lines[0]), &row) != nil || row.Player != one || row.Delta != 10 || row.Balance == nil || !strings.HasSuffix(row.At, "+08:00") {
		t.Fatalf("export: %d lines, %+v", len(lines), row)
	}
}

func TestAdminAuditFindsAForgottenEntry(t *testing.T) {
	s := startAdmin(t)
	defer s.stop()
	c, player, _ := s.newPlayer("一")
	if _, err := s.play(c, player, "leak", 7); err != nil {
		t.Fatal(err)
	}
	s.says(s.admin(1, "audit"), "差 +7", "命令 leak 改了它，没有记流水", "有 1 处")
	s.says(s.admin(1, "audit", player), "有 1 处")
}

func TestAdminBansKicksAndAnnounces(t *testing.T) {
	s := startAdmin(t)
	defer s.stop()
	ctx := context.Background()
	c, player, account := s.newPlayer("一")
	other, otherPlayer, _ := s.newPlayer("二")
	connect := func(c *testkit.Client, player string) *testkit.Socket {
		t.Helper()
		socket, err := c.Connect(ctx, player)
		if err != nil {
			t.Fatal(err)
		}
		return socket
	}
	mine, theirs := connect(c, player), connect(other, otherPlayer)

	s.says(s.admin(0, "notice", "今晚 8 点更新"), "还没有做")
	s.says(s.admin(0, "notice", "今晚 8 点更新", "--yes"), "已交给服务器")
	for _, socket := range []*testkit.Socket{mine, theirs} {
		frame, err := socket.Next(5 * time.Second)
		text := &wrapperspb.StringValue{}
		if err != nil || frame.GetPush().GetTopic() != "notice" || frame.GetPush().GetPayload().UnmarshalTo(text) != nil || text.Value != "今晚 8 点更新" {
			t.Fatalf("%v %v", frame, err)
		}
	}
	gone := func(socket *testkit.Socket) {
		t.Helper()
		if frame, err := socket.Next(5 * time.Second); err == nil {
			t.Fatalf("still connected: %v", frame)
		}
	}

	// Kicked: the connection and the session end at once, although the gateway remembers sessions; signing in works.
	s.says(s.admin(1, "kick", player, "--yes"), "--reason")
	s.admin(0, "kick", player, "--reason", "卡住了", "--yes")
	gone(mine)
	if _, err := s.play(c, player, "earn", 1); testkit.Code(err) != "UNAUTHENTICATED" {
		t.Fatalf("the old session after a kick: %v", err)
	}
	c, _, err := s.signIn("一")
	if err != nil {
		t.Fatal(err)
	}
	mine = connect(c, player)

	// Banned: out at once, told why, and only this account.
	s.says(s.admin(1, "ban", player, "--reason", "外挂", "--yes"), "--days")
	s.says(s.admin(0, "ban", player, "--reason", "外挂", "--days", "3"), "3 天", "还没有做")
	if _, err := s.play(c, player, "earn", 1); err != nil {
		t.Fatal(err)
	}
	s.admin(0, "ban", player, "--reason", "外挂", "--days", "3", "--yes")
	gone(mine)
	if _, err := s.play(c, player, "earn", 1); testkit.Code(err) != "UNAUTHENTICATED" {
		t.Fatalf("the session of a banned account: %v", err)
	}
	if _, _, err := s.signIn("一"); testkit.Code(err) != "PERMISSION_DENIED" || !strings.Contains(err.Error(), "外挂") {
		t.Fatalf("sign-in while banned: %v", err)
	}
	if _, err := s.play(other, otherPlayer, "earn", 1); err != nil {
		t.Fatalf("another player: %v", err)
	}
	s.says(s.admin(0, "bans"), account, "外挂")
	s.says(s.admin(0, "find", player), "封禁：到 ", "外挂", "3 天")

	s.admin(0, "unban", account, "--reason", "申诉成功", "--yes")
	s.says(s.admin(1, "unban", account, "--reason", "申诉成功", "--yes"), "没有封着")
	if _, _, err := s.signIn("一"); err != nil {
		t.Fatalf("after the ban: %v", err)
	}
	s.says(s.admin(0, "log", player), "kick", "ban", "unban", "没有成功")
}

func TestAdminWorksWhileTheServerIsStopped(t *testing.T) {
	s := startAdmin(t)
	_, player, _ := s.newPlayer("一")
	s.stop()
	s.admin(0, "grant", player, "--id", "stop-1", "--items", "currency/coins:100", "--note", "停机补偿", "--yes")
	s.coins(player, "115")
	s.says(s.admin(0, "notice", "没有人听得到", "--yes"), "可能停着")
	s.says(s.admin(0, "help"), "grant", "audit")

	// A wrong folder is no empty server.
	var out, errOut bytes.Buffer
	if code := run(purseGame, []string{"admin", "bans", "-config", filepath.Join(s.dir, "server.json"), "-data", filepath.Join(s.dir, "nowhere")}, &out, &errOut); code != 1 || !strings.Contains(errOut.String(), "没有存档") {
		t.Fatalf("%d %s", code, errOut.String())
	}
}
