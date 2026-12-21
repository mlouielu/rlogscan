// rlogs through the Cap'n Proto C++ library, for rlogscan/reader.py: every field is found by name in cereal's
// compiled-in schema, so no hand-kept offsets and no schema file read at runtime.
//
// The hot reads skip capnp's reader where the words are laid out simply: an event's union member and time (to skip
// the others), CAN frames, and number / bool / enum fields of an event's own struct are read from the words at the
// schema's offsets, every pointer checked to stay inside its segment. An event laid out otherwise (a far pointer,
// a section past its segment) goes through a reader, as does every event with rlog_fast(0), the reference the
// reads from words are tested against.
//
//   rlog_span     the first and last event time, and the number of events, initData left out
//   rlog_can      every frame of Event.can (or sendcan): time, address, src, first 8 data bytes, data length
//   rlog_picked   only the (src, address) pairs asked for, 8-byte frames
//   rlog_fields   any Event member's fields by name, down a path of struct / list fields (the dynamic API)
//   rlog_text     a Text field by name, down such a path
//   rlog_cereal_hash  the hash of the cereal C++ this was built from (RLOGSCAN_CEREAL_HASH, set by rlogscan build)
//   rlog_source_hash  the hash of csrc/ it was built from (RLOGSCAN_SOURCE_HASH, set by rlogscan build)
//   rlog_built_from   the openpilot it was built against, as git describes it (RLOGSCAN_BUILT_FROM)
//   rlog_shipped  1 for the prebuilt reader in the PyPI wheels, compiled against an openpilot release; 0 otherwise
//   rlog_fast     reads from words on or off
//   rlog_abi      the version of these signatures
//
// Build: rlogscan build (rlogscan/build.py)
#include <atomic>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <string>
#include <vector>

#include <capnp/dynamic.h>
#include <capnp/serialize.h>
#include <kj/debug.h>
#include <kj/exception.h>

#include "log.capnp.h"

#ifndef RLOGSCAN_CEREAL_HASH
#define RLOGSCAN_CEREAL_HASH "unknown"
#endif
#ifndef RLOGSCAN_SOURCE_HASH
#define RLOGSCAN_SOURCE_HASH "unknown"
#endif
#ifndef RLOGSCAN_BUILT_FROM
#define RLOGSCAN_BUILT_FROM "unknown"
#endif
#ifndef RLOGSCAN_SHIPPED
#define RLOGSCAN_SHIPPED 0
#endif

namespace {

// the error a call returns, per thread: reader.py calls in from several at once, and reads it before its next call
thread_local std::string g_error;

const char *fail(const std::string &what) {
  g_error = what;
  return g_error.c_str();
}

// The rlog as capnp words. A Python bytes buffer is 8-aligned in practice; if not, it is copied
struct Words {
  kj::Array<capnp::word> copy;
  kj::ArrayPtr<const capnp::word> words;
  Words(const unsigned char *buf, size_t bytes) {
    size_t n = bytes / sizeof(capnp::word);
    if (reinterpret_cast<uintptr_t>(buf) % alignof(capnp::word) == 0) {
      words = kj::arrayPtr(reinterpret_cast<const capnp::word *>(buf), n);
    } else {
      copy = kj::heapArray<capnp::word>(n);
      memcpy(copy.begin(), buf, n * sizeof(capnp::word));
      words = copy.asPtr();
    }
  }
};

capnp::ReaderOptions options() {
  capnp::ReaderOptions o;
  o.traversalLimitInWords = UINT64_MAX;  // as LogReader: an rlog is trusted
  return o;
}

// Where Event keeps its union discriminant (in 16-bit units) and logMonoTime (in 64-bit units) in its data section
const uint32_t DISCRIMINANT = capnp::Schema::from<cereal::Event>().getProto().getStruct().getDiscriminantOffset();
const uint32_t MONO_TIME =
    capnp::Schema::from<cereal::Event>().getFieldByName("logMonoTime").getProto().getSlot().getOffset();

// The words of a message's first segment, which the pointers read from words must stay inside
struct Seg {
  const capnp::word *begin = nullptr;
  size_t words = 0;
};

// A struct's data and pointer sections; a null pointer gives an empty one, whose fields all read as their defaults
struct Ref {
  const capnp::word *data = nullptr;
  uint32_t data_words = 0, ptr_words = 0;
};

uint64_t load64(const capnp::word *w) {
  uint64_t v;
  memcpy(&v, w, 8);
  return v;
}

// The struct the pointer at `at` points to: false unless it is null or a struct pointer whose target lies in s
bool struct_at(const Seg &s, const capnp::word *at, Ref &r) {
  r = Ref{};
  uint64_t ptr = load64(at);
  if (ptr == 0) return true;
  if ((ptr & 3) != 0) return false;  // a list, far or capability pointer
  int64_t index = (at - s.begin) + 1 + (static_cast<int32_t>(ptr & 0xffffffffu) >> 2);
  r.data_words = (ptr >> 32) & 0xffff;
  r.ptr_words = ptr >> 48;
  if (index < 0 || static_cast<size_t>(index) + r.data_words + r.ptr_words > s.words) return false;
  r.data = s.begin + index;
  return true;
}

// A list: capnp's element size code (2 bytes, 7 structs after a tag word), its count (for 7, the words after the
// tag) and its first word
struct List {
  const capnp::word *at = nullptr;
  uint32_t size = 0, count = 0;
};

// The list the pointer at `at` points to: false unless it is null or a list of bytes or structs that lies in s
bool list_at(const Seg &s, const capnp::word *at, List &l) {
  l = List{};
  uint64_t ptr = load64(at);
  if (ptr == 0) return true;
  if ((ptr & 3) != 1) return false;
  int64_t index = (at - s.begin) + 1 + (static_cast<int32_t>(ptr & 0xffffffffu) >> 2);
  l.size = (ptr >> 32) & 7;
  l.count = ptr >> 35;
  uint64_t words = l.size == 7 ? uint64_t{l.count} + 1 : l.size == 2 ? (uint64_t{l.count} + 7) / 8 : UINT64_MAX;
  if (words == UINT64_MAX || index < 0 || static_cast<uint64_t>(index) + words > s.words) return false;
  l.at = s.begin + index;
  return true;
}

// Pointer i of a struct, nullptr past its pointer section (a pointer the writer's schema didn't have: null)
const capnp::word *pointer(const Ref &r, uint32_t i) { return i < r.ptr_words ? r.data + r.data_words + i : nullptr; }

// The data section's bytes at byte offset `at` as a T, zero past its end (a field the writer's schema didn't have)
template <typename T>
T data_at(const Ref &r, size_t at) {
  T v{};
  if (at + sizeof(T) <= size_t{r.data_words} * 8) memcpy(&v, reinterpret_cast<const unsigned char *>(r.data) + at, sizeof(T));
  return v;
}

// What a message's words say without building a reader: its length (header and segments), its Event's union member
// and logMonoTime, and the root struct, for the reads from words below. ok false when the message isn't laid out
// simply (a far root pointer, sections past the end of the buffer): the caller builds a reader for it then
struct Peek {
  bool ok = false;
  size_t words = 0;
  uint16_t which = 0;
  uint64_t time = 0;
  Seg seg;
  Ref root;
};

Peek peek(kj::ArrayPtr<const capnp::word> rest) {
  Peek p;
  const auto *h = reinterpret_cast<const uint32_t *>(rest.begin());
  uint64_t nseg = static_cast<uint64_t>(h[0]) + 1;
  size_t header = (nseg + 2) / 2;  // the segment count and nseg sizes, 32 bits each, padded to a word
  if (nseg > 512 || header > rest.size()) return p;
  size_t total = header;
  for (uint64_t i = 0; i < nseg; ++i) total += h[1 + i];
  if (total > rest.size()) return p;
  p.words = total;
  p.seg = {rest.begin() + header, h[1]};
  if (p.seg.words == 0 || load64(p.seg.begin) == 0 || !struct_at(p.seg, p.seg.begin, p.root)) return p;
  p.which = data_at<uint16_t>(p.root, DISCRIMINANT * 2);  // past the data section: 0, the default
  p.time = data_at<uint64_t>(p.root, MONO_TIME * 8);
  p.ok = true;
  return p;
}

std::atomic<bool> g_fast{true};  // the reads from words below; off, every event goes through a reader (rlog_fast)

// f(event) for every message of the rlog; with want >= 0, only those whose union member is want: the others are
// skipped from their words, without a reader (building one per message is most of a pass over the log). fast(peek),
// when it returns true, has read the message from its words, and no reader is built for it
template <typename G, typename F>
void each_event(const unsigned char *buf, size_t bytes, int want, G &&fast, F &&f) {
  Words w(buf, bytes);
  auto rest = w.words;
  auto opts = options();
  while (rest.size() > 0) {
    Peek p = peek(rest);
    if (p.ok && ((want >= 0 && p.which != want) || (g_fast && fast(p)))) {
      rest = kj::arrayPtr(rest.begin() + p.words, rest.end());
      continue;
    }
    capnp::FlatArrayMessageReader msg(rest, opts);
    f(msg.getRoot<cereal::Event>());
    rest = kj::arrayPtr(msg.getEnd(), rest.end());
  }
}

bool no_fast(const Peek &) { return false; }

// Where CanData keeps address, src and dat, and Event its can and sendcan lists. ok false (every CAN event through
// a reader) unless address and src are a UInt32 and a UInt8 defaulting to 0 and dat is Data
struct CanLayout {
  bool ok = false;
  uint32_t can = 0, sendcan = 0, address = 0, src = 0, dat = 0;
};

CanLayout can_layout() {
  auto ev = capnp::Schema::from<cereal::Event>();
  auto cd = capnp::Schema::from<cereal::CanData>();
  auto a = cd.getFieldByName("address").getProto().getSlot();
  auto s = cd.getFieldByName("src").getProto().getSlot();
  auto d = cd.getFieldByName("dat").getProto().getSlot();
  CanLayout l;
  l.can = ev.getFieldByName("can").getProto().getSlot().getOffset();
  l.sendcan = ev.getFieldByName("sendcan").getProto().getSlot().getOffset();
  l.address = a.getOffset() * 4;
  l.src = s.getOffset();
  l.dat = d.getOffset();
  l.ok = a.getType().which() == capnp::schema::Type::UINT32 && a.getDefaultValue().getUint32() == 0 &&
         s.getType().which() == capnp::schema::Type::UINT8 && s.getDefaultValue().getUint8() == 0 &&
         d.getType().which() == capnp::schema::Type::DATA;
  return l;
}

const CanLayout CAN = can_layout();

// The frames of a CAN event's list (Event pointer `slot`) from its words: frame(address, src, dat) for those
// wanted(address, src), dat read only for them. false when the words aren't laid out simply: the caller undoes any
// frames taken and reads the event through a reader
template <typename W, typename E>
bool can_words(const Peek &p, uint32_t slot, W &&wanted, E &&frame) {
  if (!CAN.ok) return false;
  const capnp::word *at = pointer(p.root, slot);
  List l;
  if (at == nullptr || !list_at(p.seg, at, l)) return false;
  if (l.at == nullptr) return true;  // a null list: no frames
  if (l.size != 7) return false;
  uint64_t tag = load64(l.at);
  if ((tag & 3) != 0) return false;
  uint64_t n = (tag & 0xffffffffu) >> 2;
  uint32_t dw = (tag >> 32) & 0xffff, pw = tag >> 48;
  if (n * (uint64_t{dw} + pw) > l.count) return false;
  const capnp::word *e = l.at + 1;
  for (uint64_t i = 0; i < n; ++i, e += dw + pw) {
    Ref r{e, dw, pw};
    uint32_t address = data_at<uint32_t>(r, CAN.address);
    uint8_t src = data_at<uint8_t>(r, CAN.src);
    if (!wanted(address, src)) continue;
    List d;
    const capnp::word *dp = pointer(r, CAN.dat);
    if (dp != nullptr && (!list_at(p.seg, dp, d) || (d.at != nullptr && d.size != 2))) return false;
    frame(address, src, kj::arrayPtr(reinterpret_cast<const kj::byte *>(d.at), d.at ? d.count : 0));
  }
  return true;
}

// A number, bool or enum field of a struct read from its words: its kind, offset (in its own size; bits for a
// bool) and default, which capnp stores XORed into the field
struct Direct {
  capnp::schema::Type::Which kind;
  uint32_t offset;
  uint64_t flip;
};

// The field read from words, when it can be: a slot (not a group) outside any union (a union member not set reads
// as an error through the reader) of a number, bool or enum type
bool direct(capnp::StructSchema::Field f, Direct &d) {
  auto proto = f.getProto();
  if (!proto.isSlot() || proto.getDiscriminantValue() != capnp::schema::Field::NO_DISCRIMINANT) return false;
  auto slot = proto.getSlot();
  auto v = slot.getDefaultValue();
  using T = capnp::schema::Type;
  d.kind = slot.getType().which();
  d.offset = slot.getOffset();
  switch (d.kind) {
    case T::BOOL: d.flip = v.getBool(); return true;
    case T::INT8: d.flip = static_cast<uint8_t>(v.getInt8()); return true;
    case T::INT16: d.flip = static_cast<uint16_t>(v.getInt16()); return true;
    case T::INT32: d.flip = static_cast<uint32_t>(v.getInt32()); return true;
    case T::INT64: d.flip = static_cast<uint64_t>(v.getInt64()); return true;
    case T::UINT8: d.flip = v.getUint8(); return true;
    case T::UINT16: d.flip = v.getUint16(); return true;
    case T::UINT32: d.flip = v.getUint32(); return true;
    case T::UINT64: d.flip = v.getUint64(); return true;
    case T::ENUM: d.flip = v.getEnum(); return true;
    case T::FLOAT32: {
      float x = v.getFloat32();
      uint32_t b;
      memcpy(&b, &x, 4);
      d.flip = b;
      return true;
    }
    case T::FLOAT64: {
      double x = v.getFloat64();
      memcpy(&d.flip, &x, 8);
      return true;
    }
    default: return false;
  }
}

template <typename U>
U bits(const Ref &r, const Direct &d) {
  return static_cast<U>(data_at<U>(r, size_t{d.offset} * sizeof(U)) ^ static_cast<U>(d.flip));
}

// As number() gives the field through the reader
double direct_value(const Ref &r, const Direct &d) {
  using T = capnp::schema::Type;
  switch (d.kind) {
    case T::BOOL: return ((data_at<uint8_t>(r, d.offset / 8) >> (d.offset % 8)) & 1) ^ d.flip;
    case T::INT8: return static_cast<int8_t>(bits<uint8_t>(r, d));
    case T::INT16: return static_cast<int16_t>(bits<uint16_t>(r, d));
    case T::INT32: return static_cast<int32_t>(bits<uint32_t>(r, d));
    case T::INT64: return static_cast<double>(static_cast<int64_t>(bits<uint64_t>(r, d)));
    case T::UINT8: return bits<uint8_t>(r, d);
    case T::UINT16: case T::ENUM: return bits<uint16_t>(r, d);
    case T::UINT32: return bits<uint32_t>(r, d);
    case T::UINT64: return static_cast<double>(bits<uint64_t>(r, d));
    case T::FLOAT32: {
      uint32_t b = bits<uint32_t>(r, d);
      float x;
      memcpy(&x, &b, 4);
      return x;
    }
    case T::FLOAT64: {
      uint64_t b = bits<uint64_t>(r, d);
      double x;
      memcpy(&x, &b, 8);
      return x;
    }
    default: return NAN;
  }
}

// The first 8 bytes, zero-padded. Empty data may start at null (a null pointer read from words), which memcpy must
// never be given, even for no bytes
uint64_t first8(capnp::Data::Reader d) {
  uint64_t v = 0;
  if (d.size() > 0) memcpy(&v, d.begin(), d.size() < 8 ? d.size() : 8);
  return v;
}

double number(const capnp::DynamicValue::Reader &v) {
  switch (v.getType()) {
    case capnp::DynamicValue::BOOL: return v.as<bool>();
    case capnp::DynamicValue::INT: return static_cast<double>(v.as<int64_t>());
    case capnp::DynamicValue::UINT: return static_cast<double>(v.as<uint64_t>());
    case capnp::DynamicValue::FLOAT: return v.as<double>();
    case capnp::DynamicValue::ENUM: return v.as<capnp::DynamicEnum>().getRaw();
    default: return NAN;
  }
}

std::vector<std::string> split(const std::string &s, char sep) {
  std::vector<std::string> out;
  size_t start = 0;
  while (start <= s.size()) {
    size_t end = s.find(sep, start);
    if (end == std::string::npos) end = s.size();
    if (end > start) out.push_back(s.substr(start, end - start));
    start = end + 1;
  }
  return out;
}

// "name" or "name[i]": the name and i (-1 for none)
std::pair<std::string, long> indexed(const std::string &s) {
  size_t b = s.find('[');
  if (b == std::string::npos) return {s, -1};
  return {s.substr(0, b), std::stol(s.substr(b + 1))};
}

constexpr long ALL = -2;  // a step that takes every element, one row each

struct Step {
  capnp::StructSchema::Field field;
  long elem;  // -1 a struct, >= 0 that element of a List(struct), ALL every element
};

struct Spec {
  capnp::StructSchema::Field field;
  long elem;  // -1 the value itself, >= 0 that element of a list, -3 the list's length
};

// An Event member and a path in it, resolved against the schema once
struct Path {
  capnp::StructSchema::Field member;
  uint16_t which;
  bool member_all;  // "*": every element of the member, itself a list
  std::vector<Step> steps;
  capnp::StructSchema leaf;  // the struct the path ends at
};

// path: '/'-separated "name" (a struct field), "name[i]" (element i of a List(struct) field) or "*" (every element;
// the event member itself if it is the only step)
Path resolve(const char *event, const char *path) {
  KJ_IF_MAYBE(member, capnp::Schema::from<cereal::Event>().findFieldByName(event)) {
    std::vector<Step> steps;
    capnp::Type type = member->getType();
    bool member_all = false;
    for (auto &s : split(path, '/')) {
      if (s == "*") {
        KJ_REQUIRE(steps.empty() && type.isList(), "'*' is for an event that is a list", event);
        member_all = true;
        type = type.asList().getElementType();
        continue;
      }
      KJ_REQUIRE(type.isStruct(), "path step on a non-struct", s);
      auto [name, elem] = indexed(s);
      auto f = type.asStruct().getFieldByName(name);
      type = f.getType();
      if (elem >= 0) {
        KJ_REQUIRE(type.isList(), "index on a non-list", s);
        type = type.asList().getElementType();
      }
      steps.push_back({f, elem});
    }
    KJ_REQUIRE(type.isStruct(), "the path must end at a struct", path);
    return {*member, member->getProto().getDiscriminantValue(), member_all, std::move(steps), type.asStruct()};
  }
  KJ_FAIL_REQUIRE("no Event member", event);
}

// row(t, s) for every event whose union member is p's (with "*", for every element of it): s the struct the path
// leads to, nullptr where the path isn't there (a missing struct, an element past the end, an empty list). An event
// fast(peek) reads from its words gets no reader and no row here
template <typename F, typename G>
void each_row(const unsigned char *buf, size_t bytes, const Path &p, F &&row, G &&fast) {
  each_event(buf, bytes, p.which, fast, [&](cereal::Event::Reader ev) {
    if (static_cast<uint16_t>(ev.which()) != p.which) return;
    uint64_t t = ev.getLogMonoTime();
    capnp::DynamicStruct::Reader top = capnp::toDynamic(ev);
    if (p.member_all) {
      auto list = top.get(p.member).as<capnp::DynamicList>();
      if (list.size() == 0) row(t, nullptr);
      for (auto e : list) {
        auto s = e.as<capnp::DynamicStruct>();
        row(t, &s);
      }
      return;
    }
    auto cur = top.get(p.member).as<capnp::DynamicStruct>();
    for (auto &st : p.steps) {
      if (!cur.has(st.field)) {
        row(t, nullptr);
        return;
      }
      if (st.elem < 0) {
        cur = cur.get(st.field).as<capnp::DynamicStruct>();
      } else {
        auto list = cur.get(st.field).as<capnp::DynamicList>();
        if (static_cast<size_t>(st.elem) >= list.size()) {
          row(t, nullptr);
          return;
        }
        cur = list[st.elem].as<capnp::DynamicStruct>();
      }
    }
    row(t, &cur);
  });
}

}  // namespace

extern "C" {

const char *rlog_cereal_hash() { return RLOGSCAN_CEREAL_HASH; }

const char *rlog_source_hash() { return RLOGSCAN_SOURCE_HASH; }

const char *rlog_built_from() { return RLOGSCAN_BUILT_FROM; }

int rlog_shipped() { return RLOGSCAN_SHIPPED; }

// bumped on every change of these functions' signatures, so reader.py refuses a stale build instead of crashing
int rlog_abi() { return 5; }

// Reads from words on (1, the default) or off (0, every event through a reader, as a reference for them); the
// previous setting
int rlog_fast(int on) {
  return g_fast.exchange(on != 0);
}

// The first and last logMonoTime of the rlog's events, and how many there are (0 and both times 0 for none).
// initData is left out: every segment of a device's route repeats it at its top, stamped when logging began
const char *rlog_span(const unsigned char *buf, size_t bytes, uint64_t *first, uint64_t *last, size_t *count) {
  size_t n = 0;
  uint64_t lo = UINT64_MAX, hi = 0;
  auto take = [&](uint16_t which, uint64_t t) {
    if (which == static_cast<uint16_t>(cereal::Event::INIT_DATA)) return;
    if (t < lo) lo = t;
    if (t > hi) hi = t;
    ++n;
  };
  try {
    Words w(buf, bytes);
    auto rest = w.words;
    auto opts = options();
    while (rest.size() > 0) {
      Peek p = peek(rest);
      if (p.ok) {
        take(p.which, p.time);
        rest = kj::arrayPtr(rest.begin() + p.words, rest.end());
        continue;
      }
      capnp::FlatArrayMessageReader msg(rest, opts);
      auto ev = msg.getRoot<cereal::Event>();
      take(static_cast<uint16_t>(ev.which()), ev.getLogMonoTime());
      rest = kj::arrayPtr(msg.getEnd(), rest.end());
    }
  } catch (const kj::Exception &e) {
    return fail(e.getDescription().cStr());
  }
  *first = n ? lo : 0;
  *last = hi;
  *count = n;
  return nullptr;
}

const char *rlog_can(const unsigned char *buf, size_t bytes, int sendcan, size_t capacity, uint64_t *times,
                     uint32_t *address, uint8_t *src, uint64_t *dat, uint8_t *len, size_t *used) {
  size_t n = 0;
  auto take = [&](uint64_t t, uint32_t a, uint8_t s, kj::ArrayPtr<const kj::byte> d) {
    if (n >= capacity) KJ_FAIL_REQUIRE("frame buffer exhausted");
    times[n] = t;
    address[n] = a;
    src[n] = s;
    dat[n] = first8(d);
    len[n] = d.size() < 255 ? d.size() : 255;
    ++n;
  };
  auto words = [&](const Peek &p) {
    size_t before = n;
    bool ok = can_words(p, sendcan ? CAN.sendcan : CAN.can, [](uint32_t, uint8_t) { return true; },
                        [&](uint32_t a, uint8_t s, kj::ArrayPtr<const kj::byte> d) { take(p.time, a, s, d); });
    if (!ok) n = before;
    return ok;
  };
  int want = sendcan ? cereal::Event::SENDCAN : cereal::Event::CAN;
  try {
    each_event(buf, bytes, want, words, [&](cereal::Event::Reader ev) {
      auto which = ev.which();
      if (which != (sendcan ? cereal::Event::SENDCAN : cereal::Event::CAN)) return;
      auto frames = sendcan ? ev.getSendcan() : ev.getCan();
      uint64_t t = ev.getLogMonoTime();
      for (auto c : frames) take(t, c.getAddress(), c.getSrc(), c.getDat());
    });
  } catch (const kj::Exception &e) {
    *used = n;
    return fail(e.getDescription().cStr());
  }
  *used = n;
  return nullptr;
}

// The picked frames: key = src * 2048 + address, 8-byte frames only, span = first and last CAN batch time
const char *rlog_picked(const unsigned char *buf, size_t bytes, size_t capacity, const uint32_t *want, size_t nwant,
                        uint64_t *times, uint64_t *payloads, uint32_t *keys, uint64_t *span, size_t *used) {
  size_t n = 0;
  span[0] = UINT64_MAX;
  span[1] = 0;
  std::vector<uint8_t> wanted(256 * 2048, 0);
  for (size_t i = 0; i < nwant; ++i) {
    if (want[i] < wanted.size()) wanted[want[i]] = 1;
  }
  auto is_wanted = [&](uint32_t addr, uint8_t s) { return addr < 2048 && wanted[s * 2048u + addr]; };
  auto take = [&](uint64_t t, uint32_t addr, uint8_t s, kj::ArrayPtr<const kj::byte> d) {
    if (d.size() != 8) return;
    if (n >= capacity) KJ_FAIL_REQUIRE("frame buffer exhausted");
    times[n] = t;
    keys[n] = s * 2048u + addr;
    payloads[n++] = first8(d);
  };
  auto words = [&](const Peek &p) {
    size_t before = n;
    bool ok = can_words(p, CAN.can, is_wanted,
                        [&](uint32_t a, uint8_t s, kj::ArrayPtr<const kj::byte> d) { take(p.time, a, s, d); });
    if (!ok) {
      n = before;
      return false;
    }
    if (p.time < span[0]) span[0] = p.time;
    if (p.time > span[1]) span[1] = p.time;
    return true;
  };
  try {
    each_event(buf, bytes, cereal::Event::CAN, words, [&](cereal::Event::Reader ev) {
      if (ev.which() != cereal::Event::CAN) return;
      uint64_t t = ev.getLogMonoTime();
      if (t < span[0]) span[0] = t;
      if (t > span[1]) span[1] = t;
      for (auto c : ev.getCan()) {
        if (is_wanted(c.getAddress(), c.getSrc())) take(t, c.getAddress(), c.getSrc(), c.getDat());
      }
    });
  } catch (const kj::Exception &e) {
    *used = n;
    return fail(e.getDescription().cStr());
  }
  *used = n;
  return nullptr;
}

// One row per event whose union member is `event` (or, with a last step "*", per element of a list), its columns
// `fields` of the struct `path` leads to (path: see resolve). fields: ','-separated "name" (a number, bool or enum),
// "name[i]" (element i of a list of numbers) or "name[len]". A path that isn't there gives a row of NaN
const char *rlog_fields(const unsigned char *buf, size_t bytes, const char *event, const char *path,
                        const char *fields, size_t capacity, uint64_t *times, double *out, size_t *used) {
  size_t n = 0;
  try {
    Path p = resolve(event, path);
    std::vector<Spec> specs;
    for (auto &s : split(fields, ',')) {
      size_t b = s.find('[');
      std::string name = b == std::string::npos ? s : s.substr(0, b);
      std::string idx = b == std::string::npos ? "" : s.substr(b + 1, s.size() - b - 2);
      specs.push_back({p.leaf.getFieldByName(name), idx.empty() ? -1 : idx == "len" ? -3 : std::stol(idx)});
    }
    size_t nspec = specs.size();

    // fields of a number, bool or enum type outside a union, of the event's struct or one struct steps below it
    // (no list elements): read from words
    std::vector<Direct> direct_specs(nspec);
    bool from_words = !p.member_all && p.member.getProto().isSlot();
    std::vector<uint32_t> step_slots;
    for (auto &st : p.steps) {
      auto proto = st.field.getProto();
      from_words = from_words && st.elem < 0 && proto.isSlot() &&
                   proto.getDiscriminantValue() == capnp::schema::Field::NO_DISCRIMINANT;
      if (from_words) step_slots.push_back(proto.getSlot().getOffset());
    }
    for (size_t k = 0; from_words && k < nspec; ++k) {
      from_words = specs[k].elem == -1 && direct(specs[k].field, direct_specs[k]);
    }
    uint32_t member_slot = from_words ? p.member.getProto().getSlot().getOffset() : 0;
    auto words = [&](const Peek &pk) {
      if (!from_words) return false;
      Ref cur;  // a null member, or one past the pointer section: every field its default, as through a reader
      const capnp::word *at = pointer(pk.root, member_slot);
      if (at != nullptr && !struct_at(pk.seg, at, cur)) return false;
      bool there = true;  // a null struct down the steps: a row of NaN, as through a reader
      for (uint32_t slot : step_slots) {
        at = pointer(cur, slot);
        Ref next;
        if (at != nullptr && !struct_at(pk.seg, at, next)) return false;
        if (next.data == nullptr) {
          there = false;
          break;
        }
        cur = next;
      }
      if (n >= capacity) KJ_FAIL_REQUIRE("row buffer exhausted");
      times[n] = pk.time;
      for (size_t k = 0; k < nspec; ++k) out[n * nspec + k] = there ? direct_value(cur, direct_specs[k]) : NAN;
      ++n;
      return true;
    };

    each_row(buf, bytes, p, [&](uint64_t t, const capnp::DynamicStruct::Reader *s) {
      if (n >= capacity) KJ_FAIL_REQUIRE("row buffer exhausted");
      times[n] = t;
      for (size_t k = 0; k < nspec; ++k) {
        double v = NAN;
        if (s != nullptr) {
          auto &sp = specs[k];
          if (sp.elem == -1) {
            v = number(s->get(sp.field));
          } else {
            auto list = s->get(sp.field).as<capnp::DynamicList>();
            if (sp.elem == -3) v = list.size();
            else if (static_cast<size_t>(sp.elem) < list.size()) v = number(list[sp.elem]);
          }
        }
        out[n * nspec + k] = v;
      }
      ++n;
    }, words);
  } catch (const kj::Exception &e) {
    *used = n;
    return fail(e.getDescription().cStr());
  }
  *used = n;
  return nullptr;
}

// The Text field `field` of the struct `path` leads to, rows as rlog_fields: the texts back to back in `text`, row
// i's from offsets[i] to offsets[i + 1] (offsets holds capacity + 1), present[i] 0 where the path isn't there
const char *rlog_text(const unsigned char *buf, size_t bytes, const char *event, const char *path, const char *field,
                      size_t capacity, uint64_t *times, uint8_t *present, size_t *offsets, char *text,
                      size_t text_capacity, size_t *used) {
  size_t n = 0;
  try {
    Path p = resolve(event, path);
    auto f = p.leaf.getFieldByName(field);
    KJ_REQUIRE(f.getType().isText(), "not a Text field", field);
    offsets[0] = 0;
    each_row(buf, bytes, p, [&](uint64_t t, const capnp::DynamicStruct::Reader *s) {
      if (n >= capacity) KJ_FAIL_REQUIRE("row buffer exhausted");
      times[n] = t;
      present[n] = s != nullptr;
      size_t end = offsets[n];
      if (s != nullptr) {
        auto v = s->get(f).as<capnp::Text>();
        if (end + v.size() > text_capacity) KJ_FAIL_REQUIRE("text buffer exhausted");
        memcpy(text + end, v.begin(), v.size());
        end += v.size();
      }
      offsets[++n] = end;
    }, no_fast);
  } catch (const kj::Exception &e) {
    *used = n;
    return fail(e.getDescription().cStr());
  }
  *used = n;
  return nullptr;
}

}  // extern "C"
