package configpack

import (
	"os"
	"path/filepath"
	"strings"
	"testing"

	"google.golang.org/protobuf/proto"
	"google.golang.org/protobuf/reflect/protodesc"
	"google.golang.org/protobuf/reflect/protoreflect"
	"google.golang.org/protobuf/types/descriptorpb"
	"google.golang.org/protobuf/types/dynamicpb"

	configv1 "github.com/konanw/GREA/tools/server-go/framework/api/configv1"
)

func field(name string, n int32, typ descriptorpb.FieldDescriptorProto_Type, typeName string, repeated bool, ext func(*descriptorpb.FieldOptions)) *descriptorpb.FieldDescriptorProto {
	label := descriptorpb.FieldDescriptorProto_LABEL_OPTIONAL
	if repeated {
		label = descriptorpb.FieldDescriptorProto_LABEL_REPEATED
	}
	f := &descriptorpb.FieldDescriptorProto{Name: proto.String(name), Number: proto.Int32(n), Type: typ.Enum(), Label: label.Enum(), JsonName: proto.String(name)}
	if typeName != "" {
		f.TypeName = proto.String(typeName)
	}
	if ext != nil {
		f.Options = &descriptorpb.FieldOptions{}
		ext(f.Options)
	}
	return f
}

func rules(r *configv1.FieldRules) func(*descriptorpb.FieldOptions) {
	return func(o *descriptorpb.FieldOptions) { proto.SetExtension(o, configv1.E_Field, r) }
}

func table(r *configv1.TableRules) func(*descriptorpb.FieldOptions) {
	return func(o *descriptorpb.FieldOptions) { proto.SetExtension(o, configv1.E_Table, r) }
}

const (
	i32 = descriptorpb.FieldDescriptorProto_TYPE_INT32
	i64 = descriptorpb.FieldDescriptorProto_TYPE_INT64
	str = descriptorpb.FieldDescriptorProto_TYPE_STRING
	msg = descriptorpb.FieldDescriptorProto_TYPE_MESSAGE
)

// schema: elements (key id, price server-only, price >= 0), orders (element ref),
// secrets (server only), texts (client only).
func schema(t *testing.T, dir string) string {
	file := &descriptorpb.FileDescriptorProto{
		Name: proto.String("sample/config.proto"), Package: proto.String("sample.config"), Syntax: proto.String("proto3"),
		Dependency: []string{"grea/config/v1/options.proto"},
		MessageType: []*descriptorpb.DescriptorProto{
			{Name: proto.String("Element"), Field: []*descriptorpb.FieldDescriptorProto{
				field("id", 1, i32, "", false, rules(&configv1.FieldRules{Required: true})),
				field("name", 2, str, "", false, nil),
				field("price", 3, i64, "", false, rules(&configv1.FieldRules{ServerOnly: true, HasMin: true, Min: 0})),
			}},
			{Name: proto.String("Order"), Field: []*descriptorpb.FieldDescriptorProto{
				field("id", 1, i32, "", false, nil),
				field("element", 2, i32, "", false, rules(&configv1.FieldRules{Ref: "elements"})),
			}},
			{Name: proto.String("Text"), Field: []*descriptorpb.FieldDescriptorProto{field("key", 1, str, "", false, nil), field("zh", 2, str, "", false, nil)}},
			{Name: proto.String("Bundle"), Field: []*descriptorpb.FieldDescriptorProto{
				field("elements", 1, msg, ".sample.config.Element", true, table(&configv1.TableRules{Key: "id"})),
				field("orders", 2, msg, ".sample.config.Order", true, table(&configv1.TableRules{Key: "id"})),
				field("secrets", 3, msg, ".sample.config.Text", true, table(&configv1.TableRules{Audience: configv1.Audience_AUDIENCE_SERVER})),
				field("texts", 4, msg, ".sample.config.Text", true, table(&configv1.TableRules{Audience: configv1.Audience_AUDIENCE_CLIENT, Key: "key"})),
			}},
		},
	}
	set := &descriptorpb.FileDescriptorSet{File: []*descriptorpb.FileDescriptorProto{
		protodesc.ToFileDescriptorProto(descriptorpb.File_google_protobuf_descriptor_proto),
		protodesc.ToFileDescriptorProto(configv1.File_grea_config_v1_options_proto), file}}
	raw, err := proto.Marshal(set)
	if err != nil {
		t.Fatal(err)
	}
	path := filepath.Join(dir, "set.pb")
	if err := os.WriteFile(path, raw, 0o644); err != nil {
		t.Fatal(err)
	}
	return path
}

func data(t *testing.T, dir string, tables map[string]string) string {
	d := filepath.Join(dir, "data")
	os.MkdirAll(d, 0o755)
	base := map[string]string{
		"elements": `[{"id": 1, "name": "apple", "price": "30"}, {"id": 2, "name": "pear", "price": "40"}]`,
		"orders":   `[{"id": 10, "element": 2}]`,
		"secrets":  `[{"key": "redeem-prefix", "zh": "FS"}]`,
		"texts":    `[{"key": "hello", "zh": "你好"}]`,
	}
	for k, v := range tables {
		base[k] = v
	}
	for k, v := range base {
		os.WriteFile(filepath.Join(d, k+".json"), []byte(v), 0o644)
	}
	return d
}

func TestBuildSplitsAudiencesStripsServerOnlyAndIsDeterministic(t *testing.T) {
	dir := t.TempDir()
	files, err := LoadDescriptors(schema(t, dir))
	if err != nil {
		t.Fatal(err)
	}
	r, err := Build(files, "sample.config.Bundle", data(t, dir, nil))
	if err != nil {
		t.Fatal(err)
	}
	d, _ := files.FindDescriptorByName("sample.config.Bundle")
	md := d.(protoreflect.MessageDescriptor)
	decode := func(b []byte) protoreflect.Message {
		m := dynamicpb.NewMessage(md)
		if err := proto.Unmarshal(b, m); err != nil {
			t.Fatal(err)
		}
		return m
	}
	server, client := decode(r.Server), decode(r.Client)
	count := func(m protoreflect.Message, name string) int {
		return m.Get(md.Fields().ByName(protoreflect.Name(name))).List().Len()
	}
	if count(server, "secrets") != 1 || count(client, "secrets") != 0 || count(server, "texts") != 0 || count(client, "texts") != 1 {
		t.Fatal("audiences not split")
	}
	el := client.Get(md.Fields().ByName("elements")).List().Get(0).Message()
	if el.Has(el.Descriptor().Fields().ByName("price")) {
		t.Fatal("server-only field reached the client bundle")
	}
	sel := server.Get(md.Fields().ByName("elements")).List().Get(0).Message()
	if sel.Get(sel.Descriptor().Fields().ByName("price")).Int() != 30 {
		t.Fatal("server bundle lost the server-only field")
	}
	again, _ := Build(files, "sample.config.Bundle", data(t, dir, nil))
	if again.Manifest.ClientVersion != r.Manifest.ClientVersion || again.Manifest.ServerVersion != r.Manifest.ServerVersion || r.Manifest.ClientVersion == r.Manifest.ServerVersion {
		t.Fatal("versions must be content hashes, stable across builds")
	}
	changed, _ := Build(files, "sample.config.Bundle", data(t, dir, map[string]string{"elements": `[{"id": 1, "name": "apple", "price": "31"}, {"id": 2, "name": "pear", "price": "40"}]`}))
	if changed.Manifest.ServerVersion == r.Manifest.ServerVersion || changed.Manifest.ClientVersion != r.Manifest.ClientVersion {
		t.Fatal("a server-only change moves only the server version")
	}
	out := filepath.Join(dir, "out")
	if err := Write(out, r); err != nil {
		t.Fatal(err)
	}
	m := dynamicpb.NewMessage(md)
	man, err := Load(out, "client", m)
	if err != nil || man.ClientVersion != r.Manifest.ClientVersion {
		t.Fatalf("load: %v", err)
	}
	os.WriteFile(filepath.Join(out, "client.bundle"), append(r.Client, 0), 0o644)
	if _, err := Load(out, "client", dynamicpb.NewMessage(md)); err == nil {
		t.Fatal("a tampered bundle must be refused")
	}
}

func TestBuildRejectsBadData(t *testing.T) {
	dir := t.TempDir()
	files, err := LoadDescriptors(schema(t, dir))
	if err != nil {
		t.Fatal(err)
	}
	cases := map[string]map[string]string{
		"duplicate key":   {"elements": `[{"id": 1}, {"id": 1}]`},
		"is not a key of": {"orders": `[{"id": 10, "element": 9}]`},
		"outside":         {"elements": `[{"id": 1, "price": "-5"}]`, "orders": `[]`},
		"unknown field":   {"orders": `[{"id": 10, "elemnt": 2}]`},
		"is required":     {"elements": `[{"name": "nameless"}]`, "orders": `[]`},
	}
	for want, tables := range cases {
		_, err := Build(files, "sample.config.Bundle", data(t, t.TempDir(), tables))
		if err == nil || !strings.Contains(err.Error(), want) {
			t.Fatalf("%s: got %v", want, err)
		}
	}
}
