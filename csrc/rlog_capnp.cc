// rlogs through the Cap'n Proto C++ library, for rlogscan/reader.py: every pointer is followed and checked by capnp
// itself and every field is found by name in cereal's compiled-in schema, so no hand-kept offsets and no schema file
// read at runtime.
//
//   rlog_span     the first and last event time, and the number of events, initData left out
//   rlog_can      every frame of Event.can (or sendcan): time, address, src, first 8 data bytes, data length
//   rlog_picked   only the (src, address) pairs asked for, 8-byte frames
//   rlog_fields   any Event member's fields by name, down a path of struct / list fields (the dynamic API)
//   rlog_text     a Text field by name, down such a path
//   rlog_cereal_hash  the hash of the cereal C++ this was built from (RLOGSCAN_CEREAL_HASH, set by build.py)
//   rlog_abi      the version of these signatures
//
// Build: see build.py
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

namespace {

std::string g_error;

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

// What a message's words say without building a reader: its length (header and segments), and its Event's union
// member and logMonoTime from the root struct's data section. ok false when the message isn't laid out simply (a
// far root pointer, segments past the end of the buffer): the caller builds a reader for it then
struct Peek {
  bool ok = false;
  size_t words = 0;
  uint16_t which = 0;
  uint64_t time = 0;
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
  const capnp::word *seg0 = rest.begin() + header;
  size_t seg0_words = h[1];
  if (seg0_words == 0) return p;
  uint64_t ptr;
  memcpy(&ptr, seg0, 8);
  if (ptr == 0 || (ptr & 3) != 0) return p;  // null, or not a struct pointer (a far one)
  int64_t offset = static_cast<int32_t>(ptr & 0xffffffffu) >> 2;
  size_t data_words = (ptr >> 32) & 0xffff;
  if (offset < 0 || 1 + offset + data_words > seg0_words) return p;
  const auto *data = reinterpret_cast<const unsigned char *>(seg0 + 1 + offset);
  if ((DISCRIMINANT + 1) * 2 <= data_words * 8) memcpy(&p.which, data + DISCRIMINANT * 2, 2);  // else 0, the default
  if ((MONO_TIME + 1) * 8 <= data_words * 8) memcpy(&p.time, data + MONO_TIME * 8, 8);
  p.ok = true;
  return p;
}

// f(event) for every message of the rlog; with want >= 0, only those whose union member is want: the others are
// skipped from their words, without a reader (building one per message is most of a pass over the log)
template <typename F>
void each_event(const unsigned char *buf, size_t bytes, F &&f, int want = -1) {
  Words w(buf, bytes);
  auto rest = w.words;
  auto opts = options();
  while (rest.size() > 0) {
    if (want >= 0) {
      Peek p = peek(rest);
      if (p.ok && p.which != want) {
        rest = kj::arrayPtr(rest.begin() + p.words, rest.end());
        continue;
      }
    }
    capnp::FlatArrayMessageReader msg(rest, opts);
    f(msg.getRoot<cereal::Event>());
    rest = kj::arrayPtr(msg.getEnd(), rest.end());
  }
}

uint64_t first8(capnp::Data::Reader d) {
  uint64_t v = 0;
  memcpy(&v, d.begin(), d.size() < 8 ? d.size() : 8);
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
// leads to, nullptr where the path isn't there (a missing struct, an element past the end, an empty list)
template <typename F>
void each_row(const unsigned char *buf, size_t bytes, const Path &p, F &&row) {
  each_event(buf, bytes, [&](cereal::Event::Reader ev) {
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
  }, p.which);
}

}  // namespace

extern "C" {

const char *rlog_cereal_hash() { return RLOGSCAN_CEREAL_HASH; }

// bumped on every change of these functions' signatures, so reader.py refuses a stale build instead of crashing
int rlog_abi() { return 4; }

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
  try {
    each_event(buf, bytes, [&](cereal::Event::Reader ev) {
      auto which = ev.which();
      if (which != (sendcan ? cereal::Event::SENDCAN : cereal::Event::CAN)) return;
      auto frames = sendcan ? ev.getSendcan() : ev.getCan();
      uint64_t t = ev.getLogMonoTime();
      for (auto c : frames) {
        if (n >= capacity) KJ_FAIL_REQUIRE("frame buffer exhausted");
        times[n] = t;
        address[n] = c.getAddress();
        src[n] = c.getSrc();
        auto d = c.getDat();
        dat[n] = first8(d);
        len[n] = d.size() < 255 ? d.size() : 255;
        ++n;
      }
    }, sendcan ? cereal::Event::SENDCAN : cereal::Event::CAN);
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
  try {
    each_event(buf, bytes, [&](cereal::Event::Reader ev) {
      if (ev.which() != cereal::Event::CAN) return;
      uint64_t t = ev.getLogMonoTime();
      if (t < span[0]) span[0] = t;
      if (t > span[1]) span[1] = t;
      for (auto c : ev.getCan()) {
        uint32_t addr = c.getAddress();
        if (addr >= 2048) continue;
        uint32_t key = c.getSrc() * 2048u + addr;
        if (!wanted[key]) continue;
        auto d = c.getDat();
        if (d.size() != 8) continue;
        if (n >= capacity) KJ_FAIL_REQUIRE("frame buffer exhausted");
        times[n] = t;
        keys[n] = key;
        payloads[n++] = first8(d);
      }
    }, cereal::Event::CAN);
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
    });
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
    });
  } catch (const kj::Exception &e) {
    *used = n;
    return fail(e.getDescription().cStr());
  }
  *used = n;
  return nullptr;
}

}  // extern "C"
