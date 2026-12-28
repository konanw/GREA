package game

import (
	"bytes"
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"io"
	"log/slog"
	"net/http"
	"os"
	"path/filepath"
	"strconv"
	"testing"
	"time"

	"google.golang.org/protobuf/proto"
	"google.golang.org/protobuf/types/known/anypb"

	ferryv1 "example.com/firefly-ferry/api/ferryv1"
	clientv1 "github.com/konanw/GREA/tools/server-go/framework/api/clientv1"
	v1 "github.com/konanw/GREA/tools/server-go/framework/api/serverv1"
	"github.com/konanw/GREA/tools/server-go/framework/config"
	"github.com/konanw/GREA/tools/server-go/framework/host"
	"github.com/konanw/GREA/tools/server-go/framework/kernel"
	"github.com/konanw/GREA/tools/server-go/framework/stack"
	"github.com/konanw/GREA/tools/server-go/framework/testkit"
)

type server struct {
	t           *testing.T
	url, secret string
	config      *config.Config
	game        stack.Game[*State]
}

// start runs the whole server in this process, with the game's own products.
func start(t *testing.T) *server {
	t.Helper()
	dir, secret := t.TempDir(), kernel.NewID()+kernel.NewID()
	table, err := os.ReadFile("../../../Project/Assets/Game/Content/Config/store.json")
	if err != nil {
		t.Fatal(err)
	}
	raw, err := os.ReadFile("../../configs/local/server.json")
	if err != nil {
		t.Fatal(err)
	}
	for name, body := range map[string][]byte{"companion.credential": []byte(secret), "sandbox.key": []byte(secret), "store.json": table} {
		if err := os.WriteFile(filepath.Join(dir, name), body, 0o600); err != nil {
			t.Fatal(err)
		}
	}
	c, err := config.Parse(raw, dir)
	if err != nil {
		t.Fatal(err)
	}
	c.Storage.SQLite.Path, c.Storage.AutoMigrate = "data", true
	c.Login.Providers[0].CredentialFile, c.Billing.Provider.KeyFile = "companion.credential", "sandbox.key"
	g, err := Factory(c)
	if err != nil {
		t.Fatal(err)
	}
	ctx, cancel := context.WithCancel(context.Background())
	ready, done := make(chan host.Ready, 1), make(chan error, 1)
	go func() {
		done <- stack.Run(ctx, c, g, stack.Options{Log: slog.New(slog.NewTextHandler(io.Discard, nil)), OnReady: func(r host.Ready) { ready <- r }})
	}()
	t.Cleanup(func() {
		cancel()
		if err := <-done; err != nil {
			t.Error(err)
		}
	})
	select {
	case r := <-ready:
		return &server{t: t, url: r.Facts["gateway.url"], secret: secret, config: c, game: g}
	case <-time.After(30 * time.Second):
		t.Fatal("not ready")
		return nil
	}
}

type player struct {
	*server
	client *testkit.Client
	id     string
	config string
}

func (s *server) signIn(account string) *player {
	s.t.Helper()
	c, in := testkit.NewClient(s.url), &clientv1.SignInReply{}
	if err := c.Call(context.Background(), "SignIn", &clientv1.SignInRequest{Provider: "companion", Credential: s.secret, Account: account}, in); err != nil {
		s.t.Fatal(err)
	}
	c.Token = in.AccessToken
	id := in.PlayerId
	if id == "" {
		id = kernel.NewID()
	}
	return &player{server: s, client: c, id: id, config: in.ConfigVersion}
}

func (p *player) execute(kind string, payload proto.Message) *v1.CommandResult {
	p.t.Helper()
	packed, _ := anypb.New(payload)
	out := &v1.CommandResult{}
	if err := p.client.Call(context.Background(), "Execute", &clientv1.ExecuteRequest{PlayerId: p.id, Command: &v1.Command{
		OperationId: kernel.NewID(), Kind: kind, ConfigVersion: p.config, Payload: packed}}, out); err != nil {
		p.t.Fatal(err)
	}
	return out
}

func (p *player) upload(base uint64, pearls int64, endless int32) *v1.CommandResult {
	p.t.Helper()
	return p.execute(Upload, &ferryv1.Upload{Save: fmt.Sprintf(`{"pearls":%d}`, pearls), Base: base, Summary: &ferryv1.Summary{Levels: 6, Stars: 15, Pearls: pearls, Endless: endless, Saved: 1}})
}

func (p *player) read(view string, query, into proto.Message) {
	p.t.Helper()
	q := &clientv1.ReadRequest{PlayerId: p.id, Kind: view}
	if query != nil {
		q.Payload, _ = anypb.New(query)
	}
	out := &v1.ReadReply{}
	if err := p.client.Call(context.Background(), "Read", q, out); err != nil {
		p.t.Fatal(err)
	}
	if out.View != nil {
		if err := out.View.UnmarshalTo(into); err != nil {
			p.t.Fatal(err)
		}
	}
}

func (p *player) order(sku string) (*v1.Order, error) {
	out := &v1.Order{}
	err := p.client.Call(context.Background(), "CreateOrder", &clientv1.CreateOrderRequest{PlayerId: p.id, IntentId: kernel.NewID(), Sku: sku}, out)
	return out, err
}

// pay is the channel telling the server that it took the money.
func (p *player) pay(o *v1.Order, transaction string, amount int64) {
	p.t.Helper()
	target := "/billing/callback/sandbox"
	body, _ := json.Marshal(map[string]string{"orderId": o.OrderId, "transactionId": transaction, "outcome": "paid", "amountMinor": strconv.FormatInt(amount, 10), "currency": o.Currency})
	stamp := strconv.FormatInt(time.Now().Unix(), 10)
	mac := hmac.New(sha256.New, []byte(p.secret))
	mac.Write([]byte(stamp + "\nPOST\n" + target + "\n"))
	mac.Write(body)
	q, _ := http.NewRequest("POST", p.url+target, bytes.NewReader(body))
	q.Header.Set("Content-Type", "application/json")
	q.Header.Set("X-Grea-Sandbox-Timestamp", stamp)
	q.Header.Set("X-Grea-Sandbox-Signature", hex.EncodeToString(mac.Sum(nil)))
	r, err := http.DefaultClient.Do(q)
	if err != nil {
		p.t.Fatal(err)
	}
	defer r.Body.Close()
	if r.StatusCode != 200 {
		p.t.Fatal("callback refused: ", r.Status)
	}
}

func (p *player) purchases(want int) []*ferryv1.Purchase {
	p.t.Helper()
	for end := time.Now().Add(10 * time.Second); ; time.Sleep(50 * time.Millisecond) {
		out := &ferryv1.Purchases{}
		p.read("purchases", nil, out)
		if len(out.Purchases) >= want || time.Now().After(end) {
			if len(out.Purchases) != want {
				p.t.Fatalf("%d purchases, want %d", len(out.Purchases), want)
			}
			return out.Purchases
		}
	}
}

func TestTwoDevicesOfOnePlayer(t *testing.T) {
	s := start(t)
	first := s.signIn("ferryman")
	if r := first.upload(0, 10, 0); r.Code != "APPLIED" {
		t.Fatal(r.Code)
	}
	second := s.signIn("ferryman")
	if second.id != first.id {
		t.Fatal("one account, two players")
	}
	cloud := &ferryv1.CloudSave{}
	second.read("save", nil, cloud)
	if cloud.Number != 1 || cloud.Save != `{"pearls":10}` || cloud.Summary.Pearls != 10 {
		t.Fatal(cloud)
	}
	if r := second.upload(1, 20, 0); r.Code != "APPLIED" {
		t.Fatal(r.Code)
	}
	// The first device has not seen the second one's save.
	if r := first.upload(1, 30, 0); r.Code != Conflict {
		t.Fatal(r.Code)
	}
	summary := &ferryv1.CloudSave{}
	first.read("summary", nil, summary)
	if summary.Number != 2 || summary.Summary.Pearls != 20 || summary.Save != "" {
		t.Fatal(summary)
	}
	if r := first.upload(2, 30, 0); r.Code != "APPLIED" {
		t.Fatal(r.Code)
	}
}

func TestSavesThatCannotBeOfThisGameAreRefused(t *testing.T) {
	p := start(t).signIn("a")
	good := &ferryv1.Summary{Levels: 1, Stars: 3}
	for _, up := range []*ferryv1.Upload{{Save: "{}"}, {Save: "{", Summary: good}, {Save: "{}", Summary: &ferryv1.Summary{Levels: 1, Stars: 4}},
		{Save: "{}", Summary: &ferryv1.Summary{Endless: maxWaves + 1}}, {Save: `"` + string(bytes.Repeat([]byte("a"), maxSave)) + `"`, Summary: good}} {
		if r := p.execute(Upload, up); r.Code != Invalid {
			t.Fatal(r.Code)
		}
	}
}

func TestAPaidOrderIsDeliveredOnceAndAPlayerCannotDeliver(t *testing.T) {
	p := start(t).signIn("a")
	p.upload(0, 10, 0)
	if r := p.execute(Grant, &v1.GrantPurchaseRequest{OrderId: "1", Sku: "pearls.700"}); r.Code == "APPLIED" {
		t.Fatal("a player delivered a product without paying")
	}
	o, err := p.order("pack.starter")
	if err != nil || o.AmountMinor != 600 || o.Currency != "CNY" || o.Status != "pending" {
		t.Fatal(o, err)
	}
	late, err := p.order("pack.starter")
	if err != nil {
		t.Fatal(err)
	}
	p.pay(late, "t0", 100)
	p.pay(o, "t1", 600)
	p.pay(o, "t1", 600)
	p.pay(o, "t2", 600)
	if got := p.purchases(1); got[0].Order != o.OrderId || got[0].Product != "pack.starter" {
		t.Fatal(got)
	}
	if _, err := p.order("pack.starter"); testkit.Code(err) != "FAILED_PRECONDITION" {
		t.Fatal("a second crate was offered: ", err)
	}
	if _, err := p.order("nothing"); testkit.Code(err) != "INVALID_ARGUMENT" {
		t.Fatal(err)
	}
	// An order from before is paid now: the money came, so it is delivered.
	p.pay(late, "t3", 600)
	p.purchases(2)
	// A delivery is no change of the save.
	if r := p.upload(1, 20, 0); r.Code != "APPLIED" {
		t.Fatal(r.Code)
	}
}

func TestRanking(t *testing.T) {
	s := start(t)
	var all []*player
	for i, waves := range []int32{5, 12, 12, 0} {
		p := s.signIn(fmt.Sprint("player", i))
		p.upload(0, 1, waves)
		all = append(all, p)
		time.Sleep(2 * time.Millisecond)
	}
	list := &ferryv1.Ranking{}
	all[0].read("ranking", &ferryv1.RankRequest{Most: 2}, list)
	if len(list.Places) != 2 || list.Places[0].Name != name(all[1].id) || list.Places[1].Name != name(all[2].id) || list.Mine == nil || list.Mine.Place != 3 || list.Mine.Waves != 5 {
		t.Fatal(list)
	}
	// An older save has a lower result; the ranking keeps the best.
	all[1].upload(1, 1, 3)
	list = &ferryv1.Ranking{}
	all[3].read("ranking", nil, list)
	if len(list.Places) != 3 || list.Places[0].Waves != 12 || list.Mine != nil {
		t.Fatal(list)
	}
}
